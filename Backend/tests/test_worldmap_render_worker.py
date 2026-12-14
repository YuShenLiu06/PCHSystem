"""地图隔离测试，覆盖 CPU 集合、子进程通信、取消和异常回收。"""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.core.db import async_session_factory
from app.models.worldmap import MapRenderRun
from app.services.worldmap import render_worker as worker


def test_cpu_partition_excludes_game_siblings_and_restores_threads(monkeypatch):
    # 8 个物理核，每个物理核的两个逻辑编号相差 8。容器另有限额。
    masks = {0: set(range(16)), 42: {0, 1, 2}}
    original = masks.copy()
    monkeypatch.setattr(worker.os, "sched_getaffinity", masks.__getitem__, raising=False)
    monkeypatch.setattr(
        worker.os, "sched_setaffinity", lambda tid, cpus: masks.update({tid: set(cpus)}),
        raising=False,
    )
    monkeypatch.setattr(worker, "_siblings", lambda cpu, **_: {cpu % 8, cpu % 8 + 8})
    monkeypatch.setattr(worker, "_cpu_budget", lambda: 6)
    monkeypatch.setattr(Path, "iterdir", lambda _: iter([Path("42")]))
    settings = get_settings().model_copy(update={
        "map_data_root": "/tmp/maps", "worldmap_cpu_exclude": "0-1,10",
        "worldmap_api_reserved_cpus": 2,
    })
    with worker.isolate_render_cpus(settings):
        plan = worker._plan
        assert plan is not None
        assert set(plan.api) == masks[0] == masks[42]
        assert set(plan.api + plan.render) == {3, 4, 5, 6, 7, 11, 12, 13, 14, 15}
        assert not {i % 8 for i in plan.api} & {i % 8 for i in plan.render}
        assert worker.render_parallelism(64, rust=True) == 4
        assert worker.render_parallelism(0, rust=True) == 4
        assert worker.render_parallelism(1, rust=False) == 1
    assert original == masks


@pytest.mark.parametrize("invalid", ["3-0", "1,,2", "-1", "all", "0-10000000"])
def test_bad_cpu_list_rejected(invalid):
    with pytest.raises(ValueError):
        worker._parse_cpus(invalid)


def test_no_cpu_after_game_exclusion_rejected(monkeypatch):
    monkeypatch.setattr(worker.os, "sched_getaffinity", lambda _: {4, 12}, raising=False)
    monkeypatch.setattr(worker, "_siblings", lambda *_a, **_kw: {4, 12})
    with pytest.raises(ValueError, match="无可用 CPU"):
        worker._cpu_plan(get_settings().model_copy(update={"worldmap_cpu_exclude": "4"}))


def test_single_cpu_uses_one_worker_and_respects_exclusion(monkeypatch):
    monkeypatch.setattr(worker.os, "sched_getaffinity", lambda _: {0, 1, 3}, raising=False)
    monkeypatch.setattr(worker, "_siblings", lambda *_a, **_kw: {0, 1})
    settings = get_settings().model_copy(update={"map_data_root": "/tmp/maps", "worldmap_cpu_exclude": "0"})
    plan = worker._cpu_plan(settings)
    assert plan.api == plan.render == (3,)
    assert plan.limit == 1


async def test_real_worker_progress_and_result(tmp_path, monkeypatch):
    monkeypatch.setenv("MAP_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("MC_WORLD_ROOT", "")
    events = []
    result = await asyncio.wait_for(
        worker.run_in_worker(on_progress=events.append, trigger_reason="manual"), timeout=25
    )
    assert result.id > 0 and result.status == "completed"
    assert events[-1].phase == "completed" and not events[-1].running


@pytest.mark.skipif(os.name != "posix", reason="POSIX 进程组回收")
@pytest.mark.parametrize("cancel", [True, False])
async def test_interrupted_worker_reaps_descendants_and_fails_only_its_run(
    cancel: bool, tmp_path: Path, monkeypatch
):
    import fcntl

    async with async_session_factory() as session:
        rows = [
            MapRenderRun(
                status="running", started_at=datetime.now(timezone.utc),
                trigger_reason="manual", tiles_updated=13,
            ) for _ in range(2)
        ]
        session.add_all(rows)
        await session.commit()
    # 真实工作进程和孙进程。用文件锁确认即使工作进程先崩溃，孙进程也停止工作。
    lock = tmp_path / "child.lock"
    grandchild = """
import fcntl, sys, time
f = open(sys.argv[1], 'w')
fcntl.flock(f, fcntl.LOCK_EX)
print('ready', flush=True)
time.sleep(60)
"""
    script = f"""
import json, subprocess, sys, time
sys.stdin.readline()
print(json.dumps({{"run_id": {rows[0].id}}}), flush=True)
assert sys.stdin.readline().strip() == 'ok'
proc = subprocess.Popen([sys.executable, '-c', {grandchild!r}, {str(lock)!r}], stdout=subprocess.PIPE)
assert proc.stdout.readline().strip() == b'ready'
print(json.dumps({{"progress": {{"running": True, "phase": "scanning"}}}}), flush=True)
if {cancel!r}:
    time.sleep(60)
sys.exit(7)
"""
    spawn = asyncio.create_subprocess_exec

    async def fake_worker(executable, *_args, **kwargs):
        return await spawn(executable, "-c", script, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_worker)
    ready = asyncio.Event()
    task = asyncio.create_task(worker.run_in_worker(on_progress=lambda _: ready.set()))
    await asyncio.wait_for(ready.wait(), 10)
    if cancel:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        with pytest.raises(RuntimeError, match="退出码 7"):
            await task
    with lock.open() as f:
        async with asyncio.timeout(3):
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    await asyncio.sleep(0.01)
    async with async_session_factory() as session:
        failed = await session.get(MapRenderRun, rows[0].id)
        other = await session.get(MapRenderRun, rows[1].id)
        assert failed.status == "failed" and failed.tiles_updated == 13
        assert other.status == "running"


def test_two_cores_split_even_when_reserve_is_two(monkeypatch):
    monkeypatch.setattr(worker.os, "sched_getaffinity", lambda _: {3, 7}, raising=False)
    monkeypatch.setattr(worker, "_siblings", lambda cpu, **_: {cpu})
    plan = worker._cpu_plan(get_settings().model_copy(update={
        "map_data_root": "/tmp/maps", "worldmap_cpu_exclude": "", "worldmap_api_reserved_cpus": 2,
    }))
    assert plan.api == (3,) and plan.render == (7,) and plan.limit == 1


def test_nested_cpu_quota_and_affinity(monkeypatch):
    files = {
        "/proc/self/cgroup": "0::/slice/app",
        "/sys/fs/cgroup/cpu.max": "max 100000",
        "/sys/fs/cgroup/slice/cpu.max": "350000 100000",
        "/sys/fs/cgroup/slice/app/cpu.max": "500000 100000",
    }

    def read(path):
        if str(path) in files:
            return files[str(path)]
        raise FileNotFoundError

    monkeypatch.setattr(Path, "read_text", read)
    monkeypatch.setattr(worker.os, "sched_getaffinity", lambda _: set(range(12)), raising=False)
    assert worker._cpu_budget() == 3
    monkeypatch.setattr(worker.os, "sched_getaffinity", lambda _: {2, 6}, raising=False)
    assert worker._cpu_budget() == 2


@pytest.mark.skipif(os.name != "posix", reason="POSIX 父进程监测")
async def test_worker_abandons_run_after_owner_disappears(tmp_path, monkeypatch):
    """模拟父进程 PID 不再匹配。锁住设置读取，让工作进程在首批提交前检测到中断。"""
    import json
    import sys

    from sqlalchemy import text

    monkeypatch.setenv("MAP_DATA_ROOT", str(tmp_path))
    async with async_session_factory() as session:
        await session.execute(text("LOCK TABLE system.settings IN ACCESS EXCLUSIVE MODE"))
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "app.services.worldmap.render_worker",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(15):
                proc.stdin.write(b'{"owner":-1,"cpus":[],"limit":1,"kwargs":{}}\n')
                while True:
                    line = await proc.stdout.readline()
                    assert line
                    message = json.loads(line)
                    if "run_id" in message:
                        break
                proc.stdin.write(b"ok\n")
                await proc.stdin.drain()
                assert await proc.wait() == 0
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        await session.rollback()
        run = await session.get(MapRenderRun, message["run_id"])
        assert run.status == "failed" and run.finished_at is not None
        assert "API" in run.error_message


def test_48_cpus_no_smt_separates_game_api_and_render(monkeypatch):
    monkeypatch.setattr(worker.os, "sched_getaffinity", lambda _: set(range(48)), raising=False)
    monkeypatch.setattr(worker, "_cpu_budget", lambda: 48)
    monkeypatch.setattr(worker, "_siblings", lambda cpu, **_: {cpu})
    plan = worker._cpu_plan(get_settings().model_copy(update={
        "map_data_root": "/tmp/maps", "worldmap_cpu_exclude": "0-3", "worldmap_api_reserved_cpus": 4,
    }))
    assert plan.api == (4, 5, 6, 7)
    assert plan.render == tuple(range(8, 48))
    monkeypatch.setattr(worker, "_plan", worker._CpuPlan((), plan.render, plan.limit))
    assert worker.render_parallelism(0, rust=True) == 40


@pytest.mark.parametrize(("limit", "expected"), [(1, 1), (2, 2), (3, 2), (8, 4)])
def test_python_auto_parallelism_respects_worker_budget(monkeypatch, limit, expected):
    monkeypatch.setattr(worker, "_cpu_budget", lambda: 48)
    monkeypatch.setattr(worker, "_plan", worker._CpuPlan((), (), limit))
    assert worker.render_parallelism(0, rust=False) == expected


async def test_worker_aborts_on_affinity_failure(monkeypatch):
    import io
    import sys

    def unavailable(cpus):
        assert cpus == (4, 5)
        raise PermissionError

    monkeypatch.setattr(worker, "_plan", None)
    monkeypatch.setattr(worker, "_bind_threads", unavailable)
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"cpus":[4,5],"limit":2}'))
    with pytest.raises(RuntimeError, match="无法绑定指定 CPU"):
        await worker._worker()
