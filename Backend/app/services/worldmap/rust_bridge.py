"""Rust 瓦片渲染引擎 (`pch-anvil-render`) 异步桥接层。

设计要点：
- 短生命周期子进程 + stdin JSON / stdout NDJSON 流式回报进度，零常驻内存与零 GIL 争抢。
- 继承渲染工作进程的调度优先级及 CPU 亲和性，不在多线程进程中使用 preexec_fn。
- 任何环境未安装二进制时，`find_rust_renderer_bin` 返回 None，调用方无缝回退 Python 多进程引擎。
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from app.services.worldmap.tile_plan import RenderRow, TilePlan

_BACKEND_DIR = Path(__file__).resolve().parents[3]
_DEV_RELEASE_BIN = (
    _BACKEND_DIR / "rust" / "pch-anvil-render" / "target" / "release" / "pch-anvil-render"
)


class LegacyRenderer(RuntimeError):
    """旧二进制没有逐区块规划协议。"""


def find_rust_renderer_bin(configured_path: str = "") -> Optional[str]:
    """按优先级定位可执行的 `pch-anvil-render` 二进制。"""
    if configured_path and configured_path.strip():
        cand = Path(configured_path.strip())
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    from_path = shutil.which("pch-anvil-render")
    if from_path:
        return from_path
    if _DEV_RELEASE_BIN.is_file() and os.access(_DEV_RELEASE_BIN, os.X_OK):
        return str(_DEV_RELEASE_BIN)
    return None


@asynccontextmanager
async def _renderer(
    bin_path: str, payload: Iterable[bytes]
) -> AsyncIterator[asyncio.StreamReader]:
    """引擎在读到 stdin EOF 后才输出结果。错误流独立排空，取消或解码失败时回收子进程。"""
    proc = await asyncio.create_subprocess_exec(
        bin_path,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=1024 * 1024,
        # 原生引擎只处理传入的数据与路径，无须继承后端的认证和数据库配置。
        env={k: v for k, v in os.environ.items() if k in (
            "PATH", "SystemRoot", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL"
        )},
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    stderr = asyncio.create_task(proc.stderr.read())
    try:
        for part in payload:
            proc.stdin.write(part)
            await proc.stdin.drain()
        proc.stdin.close()
        yield proc.stdout
        rc = await proc.wait()
        if rc != 0:
            message = (await stderr).decode("utf-8", errors="replace").strip()
            if rc == 2 and message.startswith(
                "invalid json request: unknown variant `plan`, expected `z0` or `parent` at line "
            ):
                raise LegacyRenderer(
                    "当前 pch-anvil-render 旧版缺少 plan 模式，请与后端同步更新 Rust 二进制"
                )
            raise RuntimeError(f"地图引擎失败 (rc={rc}): {message[:300]}")
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            # 管道有背压时，先排空残留输出再等待进程结束。
            await proc.stdout.read()
            await proc.wait()
        await stderr


def _plan_payload(rows: list[RenderRow], force: bool, workers: int) -> Iterable[bytes]:
    """分块编码同一个 JSON 数组，避免内存中同时保留多份百万行快照。"""
    header = json.dumps({"mode": "plan", "force": force, "workers": workers})
    yield header[:-1].encode() + b',"rows":['
    for i in range(0, len(rows), 8192):
        block = json.dumps(rows[i : i + 8192], separators=(",", ":"))
        yield (b"," if i else b"") + block[1:-1].encode()
    yield b"]}"


async def plan_tiles_rust(
    bin_path: str, *, rows: list[RenderRow], force: bool, workers: int
) -> list[TilePlan]:
    """按引擎确定的公平顺序返回瓦片。每个 id 对应其快照版本，不能用整张瓦片的最大版本替代。"""
    plans: list[TilePlan] = []
    seen: set[tuple[int, int]] = set()
    total = 0
    expected = None
    async with _renderer(bin_path, _plan_payload(rows, force, workers)) as stdout:
        try:
            async for line in stdout:
                item = json.loads(line)
                if expected is None:
                    expected = item["tiles"]
                    if (
                        item["rows"] != len(rows)
                        or type(expected) is not int
                        or not 0 <= expected <= len(rows)
                    ):
                        raise ValueError("区块快照与清单头不符")
                    continue
                key = item["tx"], item["ty"]
                ids, revisions = item["chunk_ids"], item["revisions"]
                if not all(isinstance(v, list) for v in (ids, revisions, item["cx"], item["cz"])):
                    raise ValueError("区块清单必须使用数组")
                if key in seen or not 1 <= len(ids) <= 256:
                    raise ValueError("重复瓦片或区块数量越界")
                seen.add(key)
                if not (len(ids) == len(revisions) == len(item["cx"]) == len(item["cz"])):
                    raise ValueError("区块坐标、主键和版本数量不符")
                total += len(ids)
                plans.append(TilePlan(
                    tx=key[0],
                    ty=key[1],
                    coords=list(zip(item["cx"], item["cz"])),
                    chunk_ids=ids,
                    revisions=revisions,
                    contributor=item["contributor"],
                    source_us=item["source_us"],
                ))
        except (ValueError, TypeError, KeyError) as exc:
            raise RuntimeError(f"Rust 瓦片清单协议错误: {exc}") from exc
    if expected != len(plans) or total > len(rows) or (force and total != len(rows)):
        raise RuntimeError("Rust 瓦片清单不完整")
    return plans


async def render_z0_batch_rust(
    bin_path: str,
    *,
    mc_world_root: str,
    map_data_root: str,
    dimension_key: str,
    workers: int,
    tile_tasks: list[tuple[int, int, list[tuple[int, int]]]],
    on_tile_done: Optional[Callable[[], None]] = None,
) -> dict[tuple[int, int], tuple[str, str, bool, int, int, Optional[datetime]]]:
    """调用 Rust 引擎并行渲染整批 z0 瓦片并 CAS 写盘，逐张流式回报进度。"""
    payload = json.dumps(
        {
            "mode": "z0",
            "mc_world_root": mc_world_root,
            "map_data_root": map_data_root,
            "dimension_key": dimension_key,
            "workers": workers,
            "tiles": [
                {"tx": tx, "ty": ty, "chunks": coords}
                for tx, ty, coords in tile_tasks
            ],
        },
        separators=(",", ":"),
    ).encode("utf-8")

    results: dict[tuple[int, int], tuple[str, str, bool, int, int, Optional[datetime]]] = {}
    async with _renderer(bin_path, (payload,)) as stdout:
        async for raw_line in stdout:
            text = raw_line.decode("utf-8").strip()
            if not text:
                continue
            item = json.loads(text)
            mca_ts_raw = item.get("mca_ts")
            mca_ts = (
                datetime.fromtimestamp(int(mca_ts_raw), tz=timezone.utc)
                if mca_ts_raw is not None
                else None
            )
            results[(int(item["tx"]), int(item["ty"]))] = (
                str(item["rel_path"]),
                str(item["content_hash"]),
                bool(item["created_new"]),
                int(item["size_bytes"]),
                int(item["mca_cnt"]),
                mca_ts,
            )
            if on_tile_done is not None:
                on_tile_done()

    if len(results) != len(tile_tasks) or results.keys() != {(x, y) for x, y, _ in tile_tasks}:
        raise RuntimeError("Rust 底层瓦片回执与任务不符")
    return results


async def render_parent_batch_rust(
    bin_path: str,
    *,
    map_data_root: str,
    dimension_key: str,
    parent_z: int,
    workers: int,
    parent_jobs: list[tuple[int, int, dict[tuple[int, int], str], int]],
) -> list[tuple[int, int, str, str, bool, int, int]]:
    """调用 Rust 引擎并行合成同层父级金字塔瓦片并 CAS 写盘。"""
    chunks_by_parent = {(ptx, pty): total_chunks for ptx, pty, _, total_chunks in parent_jobs}
    payload = json.dumps(
        {
            "mode": "parent",
            "map_data_root": map_data_root,
            "dimension_key": dimension_key,
            "parent_z": parent_z,
            "workers": workers,
            "tiles": [
                {
                    "ptx": ptx,
                    "pty": pty,
                    "quadrants": [
                        [dx, dy, rel_path]
                        for (dx, dy), rel_path in quadrant_paths.items()
                    ],
                }
                for ptx, pty, quadrant_paths, _ in parent_jobs
            ],
        },
        separators=(",", ":"),
    ).encode("utf-8")

    async with _renderer(bin_path, (payload,)) as stdout:
        stdout_bytes = await stdout.read()
    rendered: list[tuple[int, int, str, str, bool, int, int]] = []
    for raw_line in stdout_bytes.decode("utf-8").splitlines():
        text = raw_line.strip()
        if not text:
            continue
        item = json.loads(text)
        ptx, pty = int(item["ptx"]), int(item["pty"])
        rendered.append(
            (
                ptx,
                pty,
                str(item["rel_path"]),
                str(item["content_hash"]),
                bool(item["created_new"]),
                int(item["size_bytes"]),
                chunks_by_parent.get((ptx, pty), 0),
            )
        )
    return rendered
