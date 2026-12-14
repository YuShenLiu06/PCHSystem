"""地图批处理的 PostgreSQL 集成回归。"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, text

from app.core.db import async_session_factory
from app.models.user import WebAccount
from app.models.worldmap import LitChunk
from app.repositories import worldmap_repo as repo
from app.schemas.worldmap import ChunkReportItem

_WORLD = "minecraft:overworld"
_END = "minecraft:the_end"
_FIRST = datetime(2025, 1, 1, 8, 0, 0, 123456, tzinfo=timezone(timedelta(hours=8)))
_FIRST_US = 1_735_689_600_123_456


@pytest.mark.asyncio
async def test_summary_reads_without_waiting_for_dimension_writer():
    # 仅末地已存在且正在写入。读取概览时可以补齐其他维度，不应再插入末地。
    async with async_session_factory() as writer, async_session_factory() as reader:
        dim = await repo.get_or_create_dimension(writer, _END)
        await writer.commit()
        await repo.bump_dimension_revision(writer, dim.id)
        await reader.execute(text("SET LOCAL lock_timeout = '300ms'"))
        dims = await repo.list_dimension_summaries(reader)
        assert {d.dimension_key for d in dims} == {key for key, _ in repo.DEFAULT_DIMENSIONS}
        assert all(d.head_revision == 0 for d in dims)
        await reader.commit()

        # 目录完整时只读事务也可工作，避免每次 GET 递增主键序列。
        await reader.execute(text("SET TRANSACTION READ ONLY"))
        assert len(await repo.list_dimension_summaries(reader)) == 3


@pytest.mark.asyncio
async def test_fresh_database_creates_all_default_dimensions():
    async with async_session_factory() as session:
        dims = await repo.list_dimension_summaries(session)
        assert [(d.dimension_key, d.display_name) for d in dims] == list(repo.DEFAULT_DIMENSIONS)
        assert all(d.lit_chunk_count == d.tile_count_z0 == 0 for d in dims)


@pytest.mark.asyncio
async def test_bulk_report_deduplicates_preserves_ownership_and_microseconds(monkeypatch):
    now = _FIRST + timedelta(hours=1)
    monkeypatch.setattr(repo, "_now_utc", lambda: now)
    first = ChunkReportItem(cx=-17, cz=-1, observed_at=_FIRST)
    older = first.model_copy(update={"observed_at": _FIRST - timedelta(seconds=1)})
    newer = first.model_copy(update={"observed_at": _FIRST + timedelta(microseconds=1)})
    async with async_session_factory() as session:
        alice, bob = WebAccount(role="user"), WebAccount(role="user")
        session.add_all([alice, bob])
        await session.flush()
        assert await repo.report_lit_chunks(session, _WORLD, alice.id, [first, older]) == (1, 0, 0, 1)
        assert await repo.report_lit_chunks(session, _WORLD, bob.id, [older, first]) == (0, 0, 1, 1)
        assert await repo.report_lit_chunks(session, _WORLD, bob.id, [first, newer]) == (0, 1, 0, 2)
        dim = await repo.get_dimension_by_key(session, _WORLD)
        assert dim is not None
        rows = await repo.load_render_rows(session, dim.id)
        assert rows == [
            (rows[0][0], -17, -1, 2, _FIRST_US, _FIRST_US + 1, None, alice.id, bob.id, True)
        ]
        assert (await session.execute(select(LitChunk.tx, LitChunk.ty))).one() == (-2, -1)

        future = first.model_copy(update={"observed_at": now + timedelta(days=2)})
        assert await repo.report_lit_chunks(session, _WORLD, None, [future]) == (0, 1, 0, 3)
        after = (await repo.load_render_rows(session, dim.id))[0]
        assert after[4:9] == (_FIRST_US, _FIRST_US + 3_660_000_000, None, alice.id, bob.id)


@pytest.mark.asyncio
async def test_batch_guard_preserves_concurrent_report_and_other_dimension():
    same = ChunkReportItem(cx=0, cz=0, observed_at=_FIRST)
    other = ChunkReportItem(cx=1, cz=0, observed_at=_FIRST)
    later = _FIRST + timedelta(seconds=1)
    latest = _FIRST + timedelta(seconds=2)
    async with async_session_factory() as renderer, async_session_factory() as reporter:
        world = await repo.get_or_create_dimension(renderer, _WORLD)
        end = await repo.get_or_create_dimension(renderer, _END)
        await repo.report_lit_chunks(renderer, _WORLD, None, [same, other])
        await repo.report_lit_chunks(renderer, _END, None, [other])
        a, b = sorted(await repo.load_render_rows(renderer, world.id))
        (c,) = await repo.load_render_rows(renderer, end.id)
        await renderer.commit()

        # 渲染快照之后，玩家重新上报第一个区块。
        changed = same.model_copy(update={"observed_at": later})
        assert await repo.report_lit_chunks(reporter, _WORLD, None, [changed]) == (0, 1, 0, 2)
        await reporter.commit()
        await repo.mark_batch_chunks_rendered(
            renderer, world.id, [a[0], b[0], c[0]], [a[3], b[3], c[3]], later
        )
        fresh_a, fresh_b = sorted(await repo.load_render_rows(renderer, world.id))
        assert fresh_a[3] == 2 and fresh_a[6] is None and fresh_a[-1]
        assert fresh_b[6] == _FIRST_US + 1_000_000 and not fresh_b[-1]
        assert await repo.load_render_rows(renderer, end.id) == [c]

        # 迟到的存档扫描不得覆盖新版本、其他维度，也不得倒退归属时间。
        await repo.mark_stale_chunks(renderer, world.id, [(r[0], r[3], latest) for r in (a, b, c)])
        await repo.mark_stale_chunks(renderer, world.id, [(b[0], b[3], _FIRST)])
        stale_a, stale_b = sorted(await repo.load_render_rows(renderer, world.id))
        assert stale_a == fresh_a
        assert stale_b[5] == _FIRST_US + 2_000_000 and stale_b[-1]
        assert await repo.load_render_rows(renderer, end.id) == [c]

        # renderer 中仍保留旧维度对象。再次上报必须刷新行锁内的版本号。
        newest = same.model_copy(update={"observed_at": latest})
        assert await repo.report_lit_chunks(renderer, _WORLD, None, [newest]) == (0, 1, 0, 3)
        with pytest.raises(ValueError):
            await repo.mark_batch_chunks_rendered(renderer, world.id, [a[0]], [], later)


@pytest.mark.asyncio
async def test_large_batch_uses_arrays_and_no_chunk_identity_map():
    # 一批 128×256 个区块超过 asyncpg 单条语句绑定参数上限。
    count = 128 * 256
    items = [ChunkReportItem(cx=x, cz=-1, observed_at=_FIRST) for x in range(count)]
    async with async_session_factory() as session:
        dim = await repo.get_or_create_dimension(session, _WORLD)
        result = await repo.report_lit_chunks(session, _WORLD, None, items)
        assert result == (count, 0, 0, 1)
        assert (dim.min_cx, dim.max_cx, dim.min_cz, dim.max_cz) == (0, count - 1, -1, -1)
        rows = await repo.load_render_rows(session, dim.id)
        assert len(rows) == count
        assert not any(isinstance(obj, LitChunk) for obj in session.identity_map.values())
        await repo.mark_batch_chunks_rendered(
            session, dim.id, [r[0] for r in rows], [r[3] for r in rows], _FIRST
        )
        pending = select(func.count()).select_from(LitChunk).where(LitChunk.dirty)
        assert await session.scalar(pending) == 0


@pytest.mark.asyncio
async def test_pending_pyramid_recovers_missing_and_outdated_parents():
    async with async_session_factory() as session:
        world = await repo.get_or_create_dimension(session, _WORLD)
        end = await repo.get_or_create_dimension(session, _END)

        async def tile(dimension_id: int, z: int, tx: int, ty: int, revision: int):
            await repo.upsert_tile_and_version(
                session, dimension_id, z, tx, ty, f"{revision}.png", str(revision),
                1, None, "manual", _FIRST, revision,
            )

        # (-3, -1) 应落入 (-2, -1)，截断到零会错误地将它判为缺失。
        await tile(world.id, -1, -3, -1, 6)
        await tile(world.id, -1, -4, -2, 7)
        await tile(world.id, -2, -2, -1, 6)
        await tile(world.id, -1, 3, 5, 5)
        await tile(end.id, -2, 1, 2, 8)  # 另一维度的父级不能抵消缺失
        await tile(world.id, -1, 0, 0, 4)
        await tile(world.id, -2, 0, 0, 5)
        await tile(world.id, 0, 7, 9, 9)
        await session.commit()

        assert await repo.list_pending_pyramid_tiles(session, world.id) == {(-4, -2), (3, 5)}
        assert await repo.list_pending_pyramid_tiles(session, end.id) == set()
        await tile(world.id, -2, -2, -1, 10)
        await tile(world.id, -2, 1, 2, 10)
        assert await repo.list_pending_pyramid_tiles(session, world.id) == set()
