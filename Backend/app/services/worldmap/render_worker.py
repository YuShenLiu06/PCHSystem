"""全服地图单次渲染进程。数据库会话与 CPU 密集工作都留在子进程内。"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import signal
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.config import Settings
    from app.schemas.worldmap import RenderProgressResponse, RenderRunBrief

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _CpuPlan:
    api: tuple[int, ...]
    render: tuple[int, ...]
    limit: int


_plan: _CpuPlan | None = None


def _parse_cpus(spec: str) -> set[int]:
    """解析 Linux 的 CPU 列表，拒绝空项、倒序和异常大的范围。"""
    cpus = set()
    for part in spec.split(","):
        if not re.fullmatch(r"[0-9]{1,5}(-[0-9]{1,5})?", part.strip()):
            raise ValueError(f"无效的 CPU 列表 {spec!r}")
        lo, _, hi = part.partition("-")
        first, last = int(lo), int(hi or lo)
        if first > last or last > 65535:
            raise ValueError(f"无效的 CPU 范围 {part!r}")
        cpus.update(range(first, last + 1))
    return cpus


def _siblings(cpu: int, *, required: bool) -> set[int]:
    path = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology/thread_siblings_list")
    try:
        return _parse_cpus(path.read_text().strip())
    except (OSError, ValueError) as exc:
        if required:
            raise ValueError(f"WORLDMAP_CPU_EXCLUDE 无法核实 CPU {cpu} 的物理核拓扑") from exc
        return {cpu}


def _cpu_budget() -> int:
    """cpuset 决定可运行位置，cgroup 配额再约束并行数。"""
    try:
        budget = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        budget = os.cpu_count() or 1
    root = Path("/sys/fs/cgroup")
    # Docker 通常把当前 cgroup 挂成根。裸机 systemd 还需取当前切片与祖先中的最小限额。
    levels = [root]
    with suppress(OSError):
        for line in Path("/proc/self/cgroup").read_text().splitlines():
            if line.startswith("0::/"):
                path = root
                for part in Path(line[4:]).parts:
                    if part in ("/", ".."):
                        break
                    path /= part
                    levels.append(path)
                break
    for level in levels:
        with suppress(OSError, ValueError):
            quota, period = (level / "cpu.max").read_text().split()
            if quota != "max" and int(period) > 0:
                budget = min(budget, int(quota) // int(period))
    for name in ("cpu", "cpu,cpuacct"):
        with suppress(OSError, ValueError):
            quota_us = int((root / name / "cpu.cfs_quota_us").read_text())
            period_us = int((root / name / "cpu.cfs_period_us").read_text())
            if quota_us > 0 and period_us > 0:
                budget = min(budget, quota_us // period_us)
    return max(1, budget)


def _cpu_plan(settings: Settings) -> _CpuPlan:
    exclude = settings.worldmap_cpu_exclude.strip()
    reserve = settings.worldmap_api_reserved_cpus
    budget = _cpu_budget()
    try:
        cpus = set(os.sched_getaffinity(0))
    except (AttributeError, OSError) as exc:
        if exclude:
            raise RuntimeError("平台无法设置 WORLDMAP_CPU_EXCLUDE，拒绝与游戏服混用核心") from exc
        return _CpuPlan((), (), max(1, budget - reserve))

    if exclude:
        for cpu in _parse_cpus(exclude):
            cpus.difference_update(_siblings(cpu, required=True))
        if not cpus:
            raise ValueError("WORLDMAP_CPU_EXCLUDE 排除同物理核线程后无可用 CPU")
    if not settings.map_data_root.strip():
        return _CpuPlan(tuple(sorted(cpus)), (), 1)

    # 预留完整物理核，尽量不让 SMT 兄弟线程跨 API / 渲染池。
    # 配额小于 cpuset 时，多余位置交给 API，不扩大渲染并行数。
    limit = max(1, min(len(cpus), budget) - reserve)
    groups = []
    remaining = set(cpus)
    while remaining:
        cpu = max(remaining)
        group = (_siblings(cpu, required=False) & remaining) | {cpu}
        groups.append(group)
        remaining -= group
    # 至少三个物理核时，即使开启了超线程也给 API 留出两个不同物理核。
    api_groups = 2 if len(groups) >= 3 else 1
    render: set[int] = set()
    for group in groups[:-api_groups]:
        if len(cpus - render - group) < reserve:
            continue
        render.update(group)
        if len(render) >= limit:
            break
    if not render and len(groups) > 1:
        # 两个物理核或预留值过大时，仍将一个完整物理核分给渲染进程。
        render = min(groups, key=len)
        logger.warning("CPU 资源不足以满足预留值，渲染仅分配一个物理核")
    if not render:
        logger.warning("仅有一个物理核，API 和低优先级单线程渲染共享后端 CPU 集合")
        return _CpuPlan(tuple(sorted(cpus)), tuple(sorted(cpus)), 1)
    return _CpuPlan(tuple(sorted(cpus - render)), tuple(sorted(render)), min(limit, len(render)))


def _bind_threads(cpus: tuple[int, ...]) -> dict[int, set[int]]:
    """Linux 的亲和力逐线程生效。主线程先绑定，新线程自然继承。"""
    saved: dict[int, set[int]] = {}
    if not cpus:
        return saved
    try:
        for tid in [0, *(int(p.name) for p in Path("/proc/self/task").iterdir())]:
            try:
                old = os.sched_getaffinity(tid)
                if old != set(cpus):
                    os.sched_setaffinity(tid, cpus)
                    saved[tid] = old
                    if os.sched_getaffinity(tid) != set(cpus):
                        raise RuntimeError("CPU 亲和力受限，无法绑定指定核心")
            except ProcessLookupError:
                continue  # 启动前已有的短生命周期线程已经退出
    except BaseException:
        _restore_threads(saved)
        raise
    return saved


def _restore_threads(saved: dict[int, set[int]]) -> None:
    for tid, old in saved.items():
        with suppress(OSError):
            os.sched_setaffinity(tid, old)


@contextmanager
def isolate_render_cpus(settings: Settings) -> Iterator[None]:
    """应用生命周期内固定后端 CPU 集合，单次工作进程继承独立的渲染集合。"""
    global _plan
    if not settings.map_data_root.strip() and not settings.worldmap_cpu_exclude.strip():
        yield
        return
    plan = _cpu_plan(settings)
    try:
        saved = _bind_threads(plan.api)
    except (OSError, RuntimeError):
        if settings.worldmap_cpu_exclude.strip():
            raise
        logger.warning("系统不允许绑定 CPU，退回并行数限制和低调度优先级")
        plan = _CpuPlan((), (), plan.limit)
        saved = {}
    old_plan, _plan = _plan, plan
    logger.info("地图核分配 API=%s 渲染=%s 并行上限=%d", plan.api, plan.render, plan.limit)
    try:
        yield
    finally:
        _plan = old_plan
        _restore_threads(saved)


def render_parallelism(configured: int, *, rust: bool) -> int:
    """Rust 可使用渲染池全部配额，Python 保留低内存占用的进程数限制。"""
    # API 已绑定自己的核心，不能用 API 的掩码推断独立渲染进程的额度。
    budget = _plan.limit if _plan is not None else _cpu_budget()
    if _plan is not None and not _plan.api:
        budget = min(budget, _cpu_budget())
    if rust:
        return min(budget, 64, configured if configured > 0 else budget)
    if configured > 0:
        return min(budget, 8, configured)
    return min(budget, 4, max(2, budget // 2))


async def _fail_running(run_id: int, message: str) -> None:
    """子进程异常退出后仅补记本次任务，保留所有已提交批次计数。"""
    from sqlalchemy import update

    from app.core.db import async_session_factory
    from app.models.worldmap import MapRenderRun

    async with asyncio.timeout(5), async_session_factory() as session:
        await session.execute(
            update(MapRenderRun)
            .where(MapRenderRun.id == run_id, MapRenderRun.status == "running")
            .values(status="failed", error_message=message, finished_at=datetime.now(timezone.utc))
        )
        await session.commit()


async def _stop_group(proc: asyncio.subprocess.Process) -> None:
    """进程组只属于本次任务。主进程意外退出后仍须回收 Rust 和 Python 子进程。"""
    if os.name == "posix":
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGTERM)
        with suppress(TimeoutError):
            await asyncio.wait_for(proc.wait(), timeout=2)
        # macOS 上仅剩已退出且等待回收的进程时，killpg 可能返回 EPERM。
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
    if proc.returncode is None:
        with suppress(ProcessLookupError):
            proc.kill()
    # 避免异常退出的进程仍被其他管道持有，导致 API 关停无限等待。
    try:
        await asyncio.wait_for(proc.wait(), timeout=3)
    except TimeoutError:
        logger.error("等待地图工作进程 %d 退出超时", proc.pid)


async def run_in_worker(
    *, on_progress: Callable[[RenderProgressResponse], None], **kwargs
) -> RenderRunBrief:
    """API 仅读进度和最终结果，不传递连接、会话、SQL 或区块数据。"""
    from app.core.config import get_settings
    from app.schemas.worldmap import RenderProgressResponse, RenderRunBrief

    plan = _plan or _cpu_plan(get_settings())
    request = json.dumps({
        "owner": os.getpid(), "cpus": plan.render, "limit": plan.limit, "kwargs": kwargs,
    })
    # uvicorn --app-dir 和 pytest 可能只添加了父进程的 sys.path。
    env = os.environ.copy()
    backend = str(Path(__file__).resolve().parents[3])
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (backend, env.get("PYTHONPATH"))))
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "app.services.worldmap.render_worker",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        start_new_session=os.name == "posix", env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None
    run_id = None
    result = None
    try:
        proc.stdin.write(request.encode() + b"\n")
        await proc.stdin.drain()
        while True:
            try:
                line = await asyncio.wait_for(proc.stdout.readline(), timeout=2)
            except TimeoutError:
                if proc.returncode is None:
                    continue  # 长时间扫描可能没有进度变化
                raise RuntimeError(f"地图工作进程异常退出，退出码 {proc.returncode}") from None
            if not line:
                break
            msg = json.loads(line)
            if "run_id" in msg:
                run_id = int(msg["run_id"])
                # 子进程在收到确认后才能首次提交，取消时不会留下未知 ID 的 running 行。
                proc.stdin.write(b"ok\n")
                await proc.stdin.drain()
                proc.stdin.close()
            elif "progress" in msg:
                on_progress(RenderProgressResponse.model_validate(msg["progress"]))
            elif "result" in msg:
                result = RenderRunBrief.model_validate(msg["result"])
            elif "error" in msg:
                raise RuntimeError(msg["error"])
            else:
                raise RuntimeError("地图工作进程返回了未知消息")
        code = await proc.wait()
        if code != 0 or result is None:
            raise RuntimeError(f"地图工作进程异常退出，退出码 {code}")
        return result
    except BaseException as exc:
        proc.stdin.close()
        await _stop_group(proc)
        if run_id is not None:
            try:
                message = "地图渲染已取消" if isinstance(exc, asyncio.CancelledError) else "地图工作进程异常退出"
                await _fail_running(run_id, message)
            except Exception:
                logger.exception("无法补记地图任务 #%d 的失败状态", run_id)
        raise


async def _worker() -> None:
    global _plan
    request = json.loads(sys.stdin.readline())
    _plan = _CpuPlan((), tuple(request["cpus"]), request["limit"])
    # 先完成绑核，再导入业务模块，禁止继承 API 掩码继续算图。
    if _plan.render:
        try:
            _bind_threads(_plan.render)
        except (OSError, RuntimeError) as exc:
            message = "渲染工作进程无法绑定指定 CPU，已停止本次渲染"
            print(json.dumps({"error": message}), flush=True)
            raise RuntimeError(message) from exc
    with suppress(AttributeError, OSError):
        os.nice(10)

    # 通知管道不传给孙进程，工作进程崩溃时 API 能立即收到 EOF。
    with os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1) as wire:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        from app.core.db import async_session_factory
        from app.services.worldmap import service

        def emit(**data) -> None:
            wire.write(json.dumps(data) + "\n")

        active_run = None

        def started(run_id: int) -> None:
            nonlocal active_run
            active_run = run_id
            emit(run_id=run_id)
            if sys.stdin.readline() != "ok\n":
                raise RuntimeError("API 未确认渲染任务")

        async with async_session_factory() as session:
            task = asyncio.create_task(service._run_render_cycle_local(
                session, on_run_started=started, **request["kwargs"]
            ))
            previous = None
            try:
                while not task.done():
                    await asyncio.wait([task], timeout=0.25)
                    if active_run is not None and os.name == "posix" and os.getppid() != request["owner"]:
                        raise BrokenPipeError("API 已退出")
                    snapshot = service.get_render_progress()
                    if snapshot != previous:
                        emit(progress=snapshot.model_dump(mode="json"))
                        previous = snapshot
                result = await task
                emit(result=result.model_dump(mode="json"))
            except BrokenPipeError:
                # API 被强制终止时，不让孤儿工作进程继续写库。
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await session.rollback()
                if active_run is not None:
                    await _fail_running(active_run, "API 进程中断，已取消地图渲染")


if __name__ == "__main__":
    # 使用服务正常导入的模块实例，让并行度计算与这里共享同一个 CPU 配额。
    from app.services.worldmap import render_worker

    asyncio.run(render_worker._worker())
