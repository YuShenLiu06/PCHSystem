"""Rust 瓦片渲染引擎 (`pch-anvil-render`) 异步桥接层。

设计要点：
- 短生命周期子进程 + stdin JSON / stdout NDJSON 流式回报进度，零常驻内存与零 GIL 争抢。
- 通过 `preexec_fn` 设置 `os.nice(10)` 降权，保护同机 Minecraft 服务端与主事件循环。
- 任何环境未安装二进制时，`find_rust_renderer_bin` 返回 None，调用方无缝回退 Python 多进程引擎。
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

_BACKEND_DIR = Path(__file__).resolve().parents[3]
_DEV_RELEASE_BIN = (
    _BACKEND_DIR / "rust" / "pch-anvil-render" / "target" / "release" / "pch-anvil-render"
)


def _lower_priority() -> None:
    try:
        os.nice(10)
    except (AttributeError, OSError):
        pass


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

    preexec = _lower_priority if os.name == "posix" else None
    proc = await asyncio.create_subprocess_exec(
        bin_path,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        preexec_fn=preexec,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None

    proc.stdin.write(payload)
    await proc.stdin.drain()
    proc.stdin.close()

    results: dict[tuple[int, int], tuple[str, str, bool, int, int, Optional[datetime]]] = {}
    while True:
        raw_line = await proc.stdout.readline()
        if not raw_line:
            break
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

    stderr_bytes = await proc.stderr.read()
    rc = await proc.wait()
    if rc != 0:
        err_msg = stderr_bytes.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"pch-anvil-render z0 failed (rc={rc}): {err_msg[:300]}")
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

    preexec = _lower_priority if os.name == "posix" else None
    proc = await asyncio.create_subprocess_exec(
        bin_path,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        preexec_fn=preexec,
    )
    stdout_bytes, stderr_bytes = await proc.communicate(payload)
    if proc.returncode != 0:
        err_msg = stderr_bytes.decode("utf-8", errors="replace").strip()
        raise RuntimeError(
            f"pch-anvil-render parent z={parent_z} failed (rc={proc.returncode}): {err_msg[:300]}"
        )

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
