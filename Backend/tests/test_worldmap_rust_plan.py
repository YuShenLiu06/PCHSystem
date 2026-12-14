"""Rust 渲染计划的 Python 对照与流式协议回归。"""
import asyncio
import random
import sys
from contextlib import asynccontextmanager

import pytest

from app.services.worldmap import rust_bridge
from app.services.worldmap.tile_plan import plan_tiles_python


@pytest.mark.asyncio
async def test_rust_plan_matches_python_across_batches_and_worker_counts():
    """跨过 8192 行传输边界，覆盖负坐标、同时间贡献、空账号、整片干净和微秒精度。"""
    binary = rust_bridge.find_rust_renderer_bin()
    if binary is None:
        pytest.skip("当前环境尚未编译 Rust 渲染引擎")
    base = 2**53 + 1
    rows = [
        (
            base + i, i % 128 - 64, i // 128 - 32, i % 97 + 1,
            base + i, base + i % 5,
            None if i % 47 == 0 else base + i % 7,
            i % 3 or None, i % 5 or None, i % 41 == 0,
        )
        for i in range(9000)
    ]
    rows.append((1, -1025, 1000, 3, 1, 2, 3, None, None, False))
    random.Random(19).shuffle(rows)
    for force, workers in ((False, 1), (False, 4), (True, 4)):
        plans = await rust_bridge.plan_tiles_rust(binary, rows=rows, force=force, workers=workers)
        assert plans == plan_tiles_python(rows, force=force)

    assert await rust_bridge.plan_tiles_rust(binary, rows=[], force=True, workers=2) == []
    with pytest.raises(RuntimeError, match="重复区块"):
        await rust_bridge.plan_tiles_rust(binary, rows=rows[:1] * 2, force=True, workers=2)


@pytest.mark.parametrize("payload", [
    b"",
    b'{"rows":1,"tiles":1}\n',
    b'{"rows":2,"tiles":1}\n',
    b'{"rows":1,"tiles":1}\n{"tx":1,"ty":0,"cx":[16],"cz":[0],"chunk_ids":[1],"revisions":[]}\n',
])
@pytest.mark.asyncio
async def test_rejects_invalid_or_truncated_plan(monkeypatch, payload):
    @asynccontextmanager
    async def fake_renderer(*_args):
        stdout = asyncio.StreamReader()
        stdout.feed_data(payload)
        stdout.feed_eof()
        yield stdout

    monkeypatch.setattr(rust_bridge, "_renderer", fake_renderer)
    rows = [(1, 16, 0, 1, 0, 0, None, None, None, True)]
    with pytest.raises(RuntimeError, match="Rust 瓦片清单"):
        await rust_bridge.plan_tiles_rust("test", rows=rows, force=True, workers=1)


@pytest.mark.parametrize(("error", "expected"), [
    ("invalid json request: unknown variant `plan`, expected `z0` or `parent` at line 1 column 15",
     "同步更新 Rust 二进制"),
    ("invalid json request: missing field `rows`", "地图引擎失败"),
])
@pytest.mark.asyncio
async def test_only_report_legacy_binary_for_missing_plan(monkeypatch, error, expected):
    spawn = asyncio.create_subprocess_exec

    async def failing_renderer(_binary, **kwargs):
        return await spawn(
            sys.executable, "-c",
            "import sys; sys.stdin.read(); print(sys.argv[1], file=sys.stderr); sys.exit(2)",
            error, **kwargs,
        )

    monkeypatch.setattr(asyncio, "create_subprocess_exec", failing_renderer)
    with pytest.raises(RuntimeError, match=expected):
        await rust_bridge.plan_tiles_rust("test", rows=[], force=False, workers=1)
