"""全服世界地图 repository（worldmap schema + system.settings worldmap.*）。

全部 DB 读写集中于此（R-1），所有归属锚定 ``users.web_accounts.id``（R-5），
与 ``scoring`` 零依赖。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from itertools import islice
from typing import Optional

from sqlalchemy import and_, delete, func, literal, or_, select, text, tuple_
from sqlalchemy.dialects.postgresql import array, insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.system import SystemSetting
from app.models.worldmap import (
    LitChunk,
    MapDimension,
    MapRenderRun,
    MapTile,
    MapTileVersion,
    MapWaypoint,
    MapWaypointSubscription,
)
from app.repositories import web_account_repo
from app.schemas.worldmap import (
    ChunkAttribution,
    ChunkReportItem,
    DimensionSummary,
    RenderRunBrief,
    ServerDirectory,
    TileEntry,
    TileTriggerReason,
    TileVersionEntry,
    WaypointCreateRequest,
    WaypointItem,
    WaypointSyncUpsertItem,
    WaypointUpdateRequest,
    WorldMapSettings,
    WorldMapSettingsUpdate,
    WorldMapStorageStats,
)
from app.services.worldmap.anvil_renderer import read_waypoint_surface_y
from app.services.worldmap.rust_bridge import find_rust_renderer_bin
from app.services.worldmap.tile_plan import RenderRow

DEFAULT_DIMENSIONS: tuple[tuple[str, str], ...] = (
    ("minecraft:overworld", "主世界"),
    ("minecraft:the_nether", "下界"),
    ("minecraft:the_end", "末地"),
)

_SETTING_KEYS: dict[str, str] = {
    "sync_enabled": "worldmap.sync_enabled",
    "auto_render_enabled": "worldmap.auto_render_enabled",
    "refresh_interval_seconds": "worldmap.refresh_interval_seconds",
    "max_chunks_per_sync": "worldmap.max_chunks_per_sync",
    "enable_pixel_delta": "worldmap.enable_pixel_delta",
    "version_retention_count": "worldmap.version_retention_count",
    "version_retention_days": "worldmap.version_retention_days",
    "gc_interval_hours": "worldmap.gc_interval_hours",
    "render_engine": "worldmap.render_engine",
}
_SERVER_DIRECTORY_KEY = "worldmap.server_directory"

# 客户端上报时间戳防漂移上限：允许超前服务器最多 60s
_MAX_FUTURE_CLOCK_SKEW = timedelta(seconds=60)


class WorldMapNotFound(Exception):
    """维度 / 瓦片 / 版本 / 标点不存在。"""


class WorldMapForbidden(Exception):
    """无权查看或修改目标标点。"""


class WorldMapSurfaceUnavailable(Exception):
    """服务端没有可用于标点的地表高度。"""


class WorldMapWaypointConflict(Exception):
    """标点 UUID 或内容版本发生冲突。"""


class WorldMapWaypointVersionRequired(Exception):
    """标点更改缺少当前版本。"""


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _display_name_for_dim(dim_key: str) -> str:
    for k, name in DEFAULT_DIMENSIONS:
        if k == dim_key:
            return name
    return dim_key


def _compute_waypoint_hash(
    dimension_key: str,
    visibility: str,
    name: str,
    x: int,
    y: int,
    z: int,
    color: str,
    icon: str,
    description: Optional[str],
) -> str:
    payload = json.dumps(
        [dimension_key, visibility, name, x, y, z, color, icon, description or ""],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


async def _resolve_names(
    session: AsyncSession, account_ids: set[int]
) -> dict[int, str]:
    clean_ids = [aid for aid in account_ids if aid is not None]
    if not clean_ids:
        return {}
    briefs = await web_account_repo.resolve_account_briefs(session, clean_ids)
    return {aid: pair[0] for aid, pair in briefs.items()}


# ===========================================================================
# 设置（system.settings worldmap.*）
# ===========================================================================


def _parse_server_directory(value: object) -> ServerDirectory:
    if value is None:
        return ServerDirectory(revision=0, servers=[])
    return ServerDirectory.model_validate(value)


async def get_server_directory(session: AsyncSession) -> ServerDirectory:
    value = await session.scalar(
        select(SystemSetting.value).where(SystemSetting.key == _SERVER_DIRECTORY_KEY)
    )
    return _parse_server_directory(value)


async def get_settings_snapshot(
    session: AsyncSession, *, include_server_directory: bool = False
) -> WorldMapSettings:
    s = get_settings()
    keys = list(_SETTING_KEYS.values())
    if include_server_directory:
        keys.append(_SERVER_DIRECTORY_KEY)
    rows = await session.execute(
        select(SystemSetting.key, SystemSetting.value).where(SystemSetting.key.in_(keys))
    )
    db_vals = dict(rows.all())

    def _get(field: str, default: object) -> object:
        return db_vals.get(_SETTING_KEYS[field], default)

    raw_engine = str(_get("render_engine", s.worldmap_render_engine)).strip().lower()
    if raw_engine not in ("auto", "rust", "python"):
        raw_engine = "auto"

    return WorldMapSettings(
        sync_enabled=bool(_get("sync_enabled", s.worldmap_sync_enabled)),
        auto_render_enabled=bool(
            _get("auto_render_enabled", s.worldmap_auto_render_enabled)
        ),
        refresh_interval_seconds=int(
            _get("refresh_interval_seconds", s.worldmap_refresh_interval_seconds)
        ),
        max_chunks_per_sync=int(
            _get("max_chunks_per_sync", s.worldmap_max_chunks_per_sync)
        ),
        enable_pixel_delta=bool(
            _get("enable_pixel_delta", s.worldmap_enable_pixel_delta)
        ),
        version_retention_count=int(
            _get("version_retention_count", s.worldmap_version_retention_count)
        ),
        version_retention_days=int(
            _get("version_retention_days", s.worldmap_version_retention_days)
        ),
        gc_interval_hours=int(
            _get("gc_interval_hours", s.worldmap_gc_interval_hours)
        ),
        render_engine=raw_engine,  # type: ignore[arg-type]
        rust_renderer_available=find_rust_renderer_bin(s.worldmap_rust_bin) is not None,
        server_directory=(
            _parse_server_directory(db_vals.get(_SERVER_DIRECTORY_KEY))
            if include_server_directory else None
        ),
    )


async def update_settings(
    session: AsyncSession, body: WorldMapSettingsUpdate
) -> WorldMapSettings:
    updates = body.model_dump(exclude_none=True, exclude={"server_directory"})
    now = _now_utc()
    for field, val in updates.items():
        key = _SETTING_KEYS[field]
        stmt = pg_insert(SystemSetting).values(key=key, value=val, updated_at=now)
        stmt = stmt.on_conflict_do_update(
            index_elements=[SystemSetting.key],
            set_={"value": val, "updated_at": now},
        )
        await session.execute(stmt)
    if body.server_directory is not None:
        stmt = pg_insert(SystemSetting).values(
            key=_SERVER_DIRECTORY_KEY,
            value={**body.server_directory.model_dump(), "revision": 1},
            updated_at=now,
        )
        next_revision = SystemSetting.value["revision"].as_integer() + 1
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=[SystemSetting.key],
                set_={
                    "value": func.jsonb_set(
                        stmt.excluded.value, array(["revision"]), func.to_jsonb(next_revision)
                    ),
                    "updated_at": now,
                },
            )
        )
    await session.flush()
    return await get_settings_snapshot(session, include_server_directory=True)


# ===========================================================================
# 维度目录
# ===========================================================================


async def ensure_default_dimensions(session: AsyncSession) -> list[MapDimension]:
    """确保主世界 / 下界 / 末地三个默认维度存在（幂等）。"""
    # 已存在的维度也可能正在更新，ON CONFLICT DO NOTHING 会等待对方提交。
    # 概览请求只读现存目录，空库或部分缺失时才插入缺项。
    query = select(MapDimension).order_by(MapDimension.id)
    dims = list(await session.scalars(query))
    existing = {d.dimension_key for d in dims}
    now = _now_utc()
    missing = [
        dict(dimension_key=key, display_name=name, updated_at=now)
        for key, name in DEFAULT_DIMENSIONS
        if key not in existing
    ]
    if not missing:
        return dims
    await session.execute(
        pg_insert(MapDimension)
        .values(missing)
        .on_conflict_do_nothing(index_elements=[MapDimension.dimension_key])
    )
    return list(await session.scalars(query))


async def get_or_create_dimension(
    session: AsyncSession, dimension_key: str
) -> MapDimension:
    existing = (
        await session.execute(
            select(MapDimension).where(MapDimension.dimension_key == dimension_key)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    now = _now_utc()
    stmt = (
        pg_insert(MapDimension)
        .values(
            dimension_key=dimension_key,
            display_name=_display_name_for_dim(dimension_key),
            updated_at=now,
        )
        .on_conflict_do_nothing(index_elements=[MapDimension.dimension_key])
    )
    await session.execute(stmt)
    await session.flush()
    return (
        await session.execute(
            select(MapDimension).where(MapDimension.dimension_key == dimension_key)
        )
    ).scalar_one()


async def get_dimension_by_key(
    session: AsyncSession, dimension_key: str
) -> Optional[MapDimension]:
    return (
        await session.execute(
            select(MapDimension).where(MapDimension.dimension_key == dimension_key)
        )
    ).scalar_one_or_none()


async def _lock_dimension(session: AsyncSession, dimension_id: int) -> MapDimension:
    return (await session.execute(
        select(MapDimension)
        .where(MapDimension.id == dimension_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )).scalar_one()


async def bump_dimension_revision(session: AsyncSession, dimension_id: int) -> int:
    """行锁递增维度 ``head_revision`` 并返回新版本号。"""
    dim = await _lock_dimension(session, dimension_id)
    dim.head_revision += 1
    dim.updated_at = _now_utc()
    await session.flush()
    return dim.head_revision


async def list_dimension_summaries(session: AsyncSession) -> list[DimensionSummary]:
    dims = await ensure_default_dimensions(session)
    if not dims:
        return []

    chunk_counts = dict(
        (
            await session.execute(
                select(LitChunk.dimension_id, func.count(LitChunk.id)).group_by(
                    LitChunk.dimension_id
                )
            )
        ).all()
    )
    tile_counts = dict(
        (
            await session.execute(
                select(MapTile.dimension_id, func.count(MapTile.id))
                .where(MapTile.z == 0)
                .group_by(MapTile.dimension_id)
            )
        ).all()
    )
    return [
        DimensionSummary(
            dimension_key=d.dimension_key,
            display_name=d.display_name,
            head_revision=d.head_revision,
            lit_chunk_count=int(chunk_counts.get(d.id, 0)),
            tile_count_z0=int(tile_counts.get(d.id, 0)),
            min_cx=d.min_cx,
            max_cx=d.max_cx,
            min_cz=d.min_cz,
            max_cz=d.max_cz,
            updated_at=d.updated_at,
        )
        for d in dims
    ]


# ===========================================================================
# 点亮区块上报（按最新时间覆盖 + 贡献归属）
# ===========================================================================


# 每次仅传三个数组。维度行锁串行化同一维度的上报，在一个快照中区分新增和更新；
# 保留原始坐标顺序分配新 id，避免相同时间戳下的贡献归属随查询计划变化。
_REPORT_CHUNKS = text("""
    WITH changes AS (
        SELECT r.cx, r.cz, r.ts, r.ord, c.id
        FROM unnest(
            CAST(:xs AS integer[]), CAST(:zs AS integer[]), CAST(:times AS timestamptz[])
        ) WITH ORDINALITY AS r(cx, cz, ts, ord)
        LEFT JOIN worldmap.lit_chunks AS c
          ON c.dimension_id = :dimension_id AND c.cx = r.cx AND c.cz = r.cz
        WHERE c.id IS NULL OR r.ts > c.last_contributed_at
    ), inserted AS (
        INSERT INTO worldmap.lit_chunks (
            dimension_id, cx, cz, tx, ty, first_contributor_account_id,
            last_contributor_account_id, first_lit_at, last_contributed_at, dirty, revision
        )
        SELECT :dimension_id, cx, cz, cx >> 4, cz >> 4, :account_id,
               :account_id, ts, ts, true, :revision
        FROM changes WHERE id IS NULL ORDER BY ord
        RETURNING cx, cz
    ), updated AS (
        UPDATE worldmap.lit_chunks AS c
        SET last_contributed_at = r.ts,
            last_contributor_account_id = coalesce(:account_id, c.last_contributor_account_id),
            dirty = true, revision = :revision
        FROM changes AS r WHERE r.id = c.id AND r.ts > c.last_contributed_at
        RETURNING c.id
    )
    SELECT count(*), min(cx), max(cx), min(cz), max(cz), (SELECT count(*) FROM updated)
    FROM inserted
""")


async def report_lit_chunks(
    session: AsyncSession,
    dimension_key: str,
    account_id: Optional[int],
    items: list[ChunkReportItem],
) -> tuple[int, int, int, int]:
    """批量上报已点亮区块（MC 原生坐标 cx, cz）。

    返回 ``(newly_lit, updated_latest, ignored_older, head_revision)``：
    - 首次点亮：记录 ``first_contributor`` 与 ``last_contributor``，置 ``dirty=True``。
    - 已有区块：比较时间戳（客户端时间钳位至 ``now + 60s``），**仅更新时间戳更晚者**
      （按最新时间覆盖贡献者并置 ``dirty=True``）。
    """
    dim = await get_or_create_dimension(session, dimension_key)
    now = _now_utc()
    max_allowed = now + _MAX_FUTURE_CLOCK_SKEW

    # 批内按 (cx, cz) 去重取最新时间戳
    dedup: dict[tuple[int, int], datetime] = {}
    for item in items:
        ts = item.observed_at or now
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if ts > max_allowed:
            ts = max_allowed
        coord = (item.cx, item.cz)
        prev = dedup.get(coord)
        if prev is None or ts > prev:
            dedup[coord] = ts

    if not dedup:
        return 0, 0, 0, dim.head_revision

    # 等锁后必须重新读取 head_revision，避免并发上报复用同一版本。
    dim = await _lock_dimension(session, dim.id)
    next_rev = dim.head_revision + 1
    newly_lit = updated_latest = 0
    coords = iter(dedup)
    while batch := list(islice(coords, 8192)):
        result = await session.execute(
            _REPORT_CHUNKS,
            dict(
                dimension_id=dim.id,
                account_id=account_id,
                revision=next_rev,
                xs=[x for x, _ in batch],
                zs=[z for _, z in batch],
                times=[dedup[coord] for coord in batch],
            ),
        )
        added, min_x, max_x, min_z, max_z, updated = result.one()
        newly_lit += added
        updated_latest += updated
        if added:
            dim.min_cx = min_x if dim.min_cx is None else min(dim.min_cx, min_x)
            dim.max_cx = max_x if dim.max_cx is None else max(dim.max_cx, max_x)
            dim.min_cz = min_z if dim.min_cz is None else min(dim.min_cz, min_z)
            dim.max_cz = max_z if dim.max_cz is None else max(dim.max_cz, max_z)

    if newly_lit or updated_latest:
        dim.head_revision = next_rev
        dim.updated_at = now
        await session.flush()
    ignored_older = len(dedup) - newly_lit - updated_latest
    return newly_lit, updated_latest, ignored_older, dim.head_revision


async def list_chunks_attribution(
    session: AsyncSession,
    dimension_key: str,
    min_cx: int,
    max_cx: int,
    min_cz: int,
    max_cz: int,
) -> list[ChunkAttribution]:
    """查询视口内已点亮区块的贡献归属与所属瓦片版本（供鼠标滑过实时提示）。"""
    dim = await get_dimension_by_key(session, dimension_key)
    if dim is None:
        return []

    rows = (
        await session.execute(
            select(LitChunk).where(
                LitChunk.dimension_id == dim.id,
                LitChunk.cx >= min_cx,
                LitChunk.cx <= max_cx,
                LitChunk.cz >= min_cz,
                LitChunk.cz <= max_cz,
            )
        )
    ).scalars().all()
    if not rows:
        return []

    tile_coords = list({(r.tx, r.ty) for r in rows})
    tiles = (
        await session.execute(
            select(MapTile).where(
                MapTile.dimension_id == dim.id,
                MapTile.z == 0,
                tuple_(MapTile.tx, MapTile.ty).in_(tile_coords),
            )
        )
    ).scalars().all()
    tile_map = {(t.tx, t.ty): t for t in tiles}

    account_ids: set[int] = set()
    for r in rows:
        if r.last_contributor_account_id is not None:
            account_ids.add(r.last_contributor_account_id)
        if r.first_contributor_account_id is not None:
            account_ids.add(r.first_contributor_account_id)
    names = await _resolve_names(session, account_ids)

    result: list[ChunkAttribution] = []
    for r in rows:
        tile = tile_map.get((r.tx, r.ty))
        contrib_id = r.last_contributor_account_id or r.first_contributor_account_id
        result.append(
            ChunkAttribution(
                cx=r.cx,
                cz=r.cz,
                tx=r.tx,
                ty=r.ty,
                contributor_account_id=contrib_id,
                contributor_name=names.get(contrib_id) if contrib_id is not None else "服务器存档",
                first_contributor_name=(
                    names.get(r.first_contributor_account_id)
                    if r.first_contributor_account_id is not None
                    else "服务器存档"
                ),
                first_lit_at=r.first_lit_at,
                last_contributed_at=r.last_contributed_at,
                last_rendered_at=r.last_rendered_at,
                dirty=r.dirty,
                revision=r.revision,
                tile_version=tile.version_no if tile is not None else None,
                tile_file_path=tile.file_path if tile is not None else None,
            )
        )
    return result


# ===========================================================================
# 瓦片索引 & 版本管理
# ===========================================================================


async def upsert_tile_and_version(
    session: AsyncSession,
    dimension_id: int,
    z: int,
    tx: int,
    ty: int,
    file_path: str,
    content_hash: str,
    lit_chunk_count: int,
    contributor_account_id: Optional[int],
    trigger_reason: TileTriggerReason,
    source_timestamp: datetime,
    revision: int,
    note: Optional[str] = None,
    file_size_bytes: Optional[int] = None,
) -> tuple[MapTile, bool]:
    """在行锁内更新 ``worldmap.tiles`` 指针并向 ``tile_versions`` 追加新版本。

    返回 ``(tile, created_new_version)``：若 ``content_hash`` 未变则不产生冗余版本。
    """
    now = _now_utc()
    # 先确保行存在（并发安全占位）
    placeholder = (
        pg_insert(MapTile)
        .values(
            dimension_id=dimension_id,
            z=z,
            tx=tx,
            ty=ty,
            file_path=file_path,
            content_hash=content_hash,
            version_no=0,
            revision=revision,
            lit_chunk_count=lit_chunk_count,
            last_contributor_account_id=contributor_account_id,
            updated_at=now,
        )
        .on_conflict_do_nothing(
            index_elements=[MapTile.dimension_id, MapTile.z, MapTile.tx, MapTile.ty]
        )
    )
    await session.execute(placeholder)
    await session.flush()

    tile = (
        await session.execute(
            select(MapTile)
            .where(
                MapTile.dimension_id == dimension_id,
                MapTile.z == z,
                MapTile.tx == tx,
                MapTile.ty == ty,
            )
            .with_for_update()
        )
    ).scalar_one()

    is_first = tile.version_no == 0
    if not is_first and tile.content_hash == content_hash and trigger_reason != "rollback":
        # 高层即使像素相同，也要记住已汇总到哪个版本，避免每轮重复补建。
        if z <= -2:
            tile.revision = revision
        tile.lit_chunk_count = lit_chunk_count
        tile.updated_at = now
        if contributor_account_id is not None:
            tile.last_contributor_account_id = contributor_account_id
        await session.flush()
        return tile, False

    new_version = tile.version_no + 1
    tile.file_path = file_path
    tile.content_hash = content_hash
    tile.version_no = new_version
    tile.revision = revision
    tile.lit_chunk_count = lit_chunk_count
    tile.last_contributor_account_id = contributor_account_id
    tile.updated_at = now

    session.add(
        MapTileVersion(
            tile_id=tile.id,
            dimension_id=dimension_id,
            z=z,
            tx=tx,
            ty=ty,
            version_no=new_version,
            revision=revision,
            file_path=file_path,
            content_hash=content_hash,
            storage_kind="full",
            changed_pixels=None,
            file_size_bytes=file_size_bytes,
            lit_chunk_count=lit_chunk_count,
            contributor_account_id=contributor_account_id,
            trigger_reason=trigger_reason,
            source_timestamp=source_timestamp,
            note=note,
            created_at=now,
        )
    )
    await session.flush()
    return tile, True


async def list_tiles(
    session: AsyncSession,
    dimension_key: str,
    z: int,
    *,
    since_rev: int = 0,
) -> tuple[int, list[TileEntry]]:
    dim = await get_dimension_by_key(session, dimension_key)
    if dim is None:
        return 0, []

    stmt = select(MapTile).where(MapTile.dimension_id == dim.id, MapTile.z == z)
    if since_rev > 0:
        stmt = stmt.where(MapTile.revision > since_rev)
    stmt = stmt.order_by(MapTile.tx.asc(), MapTile.ty.asc())
    rows = (await session.execute(stmt)).scalars().all()
    names = await _resolve_names(
        session,
        {r.last_contributor_account_id for r in rows if r.last_contributor_account_id is not None},
    )
    return (
        dim.head_revision,
        [
            TileEntry(
                z=r.z,
                tx=r.tx,
                ty=r.ty,
                file_path=r.file_path,
                content_hash=r.content_hash,
                version_no=r.version_no,
                revision=r.revision,
                lit_chunk_count=r.lit_chunk_count,
                last_contributor_account_id=r.last_contributor_account_id,
                last_contributor_name=(
                    names.get(r.last_contributor_account_id)
                    if r.last_contributor_account_id is not None
                    else "服务器存档"
                ),
                updated_at=r.updated_at,
            )
            for r in rows
        ],
    )


async def get_tile_file_record(
    session: AsyncSession,
    dimension_key: str,
    z: int,
    tx: int,
    ty: int,
    *,
    version_no: Optional[int] = None,
) -> Optional[tuple[str, str, int]]:
    """查瓦片磁盘路径索引，返回 ``(file_path, content_hash, version_no)``。"""
    dim = await get_dimension_by_key(session, dimension_key)
    if dim is None:
        return None
    if version_no is not None:
        ver = (
            await session.execute(
                select(MapTileVersion).where(
                    MapTileVersion.dimension_id == dim.id,
                    MapTileVersion.z == z,
                    MapTileVersion.tx == tx,
                    MapTileVersion.ty == ty,
                    MapTileVersion.version_no == version_no,
                )
            )
        ).scalar_one_or_none()
        if ver is None:
            return None
        return ver.file_path, ver.content_hash, ver.version_no

    tile = (
        await session.execute(
            select(MapTile).where(
                MapTile.dimension_id == dim.id,
                MapTile.z == z,
                MapTile.tx == tx,
                MapTile.ty == ty,
            )
        )
    ).scalar_one_or_none()
    if tile is None:
        return None
    return tile.file_path, tile.content_hash, tile.version_no


async def get_tile_file_records_batch(
    session: AsyncSession,
    dimension_key: str,
    z: int,
    coords: list[tuple[int, int]],
) -> dict[tuple[int, int], tuple[str, str, int]]:
    """批量查询指定缩放层瓦片的磁盘路径索引（1 次查维度 + 1 次 IN 查瓦片，避免 N+1）。"""
    if not coords:
        return {}
    dim = await get_dimension_by_key(session, dimension_key)
    if dim is None:
        return {}
    from sqlalchemy import tuple_

    rows = (
        await session.execute(
            select(MapTile).where(
                MapTile.dimension_id == dim.id,
                MapTile.z == z,
                tuple_(MapTile.tx, MapTile.ty).in_(coords),
            )
        )
    ).scalars().all()
    return {
        (row.tx, row.ty): (row.file_path, row.content_hash, row.version_no)
        for row in rows
    }


async def list_tile_versions(
    session: AsyncSession,
    dimension_key: str,
    *,
    z: Optional[int] = None,
    tx: Optional[int] = None,
    ty: Optional[int] = None,
    limit: int = 50,
) -> list[TileVersionEntry]:
    dim = await get_dimension_by_key(session, dimension_key)
    if dim is None:
        return []

    stmt = select(MapTileVersion).where(MapTileVersion.dimension_id == dim.id)
    if z is not None:
        stmt = stmt.where(MapTileVersion.z == z)
    if tx is not None:
        stmt = stmt.where(MapTileVersion.tx == tx)
    if ty is not None:
        stmt = stmt.where(MapTileVersion.ty == ty)
    stmt = stmt.order_by(MapTileVersion.created_at.desc(), MapTileVersion.id.desc()).limit(limit)
    rows = (await session.execute(stmt)).scalars().all()
    if not rows:
        return []

    tile_ids = {r.tile_id for r in rows}
    tiles = (
        await session.execute(select(MapTile).where(MapTile.id.in_(tile_ids)))
    ).scalars().all()
    current_ver_by_tile = {t.id: t.version_no for t in tiles}

    names = await _resolve_names(
        session,
        {r.contributor_account_id for r in rows if r.contributor_account_id is not None},
    )
    return [
        TileVersionEntry(
            id=r.id,
            dimension_key=dimension_key,
            z=r.z,
            tx=r.tx,
            ty=r.ty,
            version_no=r.version_no,
            revision=r.revision,
            file_path=r.file_path,
            content_hash=r.content_hash,
            storage_kind=r.storage_kind,  # type: ignore[arg-type]
            changed_pixels=r.changed_pixels,
            file_size_bytes=r.file_size_bytes,
            lit_chunk_count=r.lit_chunk_count,
            contributor_account_id=r.contributor_account_id,
            contributor_name=(
                names.get(r.contributor_account_id)
                if r.contributor_account_id is not None
                else "服务器定时刷新"
            ),
            trigger_reason=r.trigger_reason,  # type: ignore[arg-type]
            source_timestamp=r.source_timestamp,
            note=r.note,
            created_at=r.created_at,
            is_current=current_ver_by_tile.get(r.tile_id) == r.version_no,
        )
        for r in rows
    ]


# ===========================================================================
# 标点管理（严格区分 public / personal / shared）
# ===========================================================================


async def _waypoint_surface_y(dimension_key: str, x: int, z: int) -> int:
    surface_y = await asyncio.to_thread(
        read_waypoint_surface_y, get_settings().mc_world_root, dimension_key, x, z
    )
    if surface_y is None:
        raise WorldMapSurfaceUnavailable("该坐标暂无可用地表高度，请选择有地形数据的位置")
    return surface_y


def _can_edit_waypoint(
    wp: MapWaypoint,
    viewer_account_id: Optional[int],
    viewer_role: Optional[str],
) -> bool:
    if viewer_account_id is None:
        return False
    if wp.owner_account_id == viewer_account_id:
        return True
    # personal 标点绝对不允许他人（含管理员）查看或修改
    if wp.visibility == "personal":
        return False
    return viewer_role in ("admin", "owner")


def _check_waypoint_version(wp: MapWaypoint, if_match: str | None) -> None:
    if if_match is None:
        raise WorldMapWaypointVersionRequired("修改标点需要提供当前内容版本")
    if if_match.strip() != f'"{wp.content_hash}"':
        raise WorldMapWaypointConflict("标点已有新版本，请刷新后重试")


def _waypoint_item(
    wp: MapWaypoint,
    dimension_key: str,
    owner_name: str,
    viewer_account_id: int | None,
    viewer_role: str | None,
    *,
    is_subscribed: bool = False,
) -> WaypointItem:
    return WaypointItem(
        id=wp.id,
        dimension_key=dimension_key,
        owner_account_id=wp.owner_account_id,
        owner_name=owner_name,
        visibility=wp.visibility,  # type: ignore[arg-type]
        name=wp.name,
        x=wp.x,
        y=wp.y,
        z=wp.z,
        color=wp.color,
        icon=wp.icon,
        description=wp.description,
        content_hash=wp.content_hash,
        revision=wp.revision,
        is_mine=wp.owner_account_id == viewer_account_id,
        can_edit=_can_edit_waypoint(wp, viewer_account_id, viewer_role),
        is_subscribed=is_subscribed,
        deleted_at=wp.deleted_at,
        created_at=wp.created_at,
        updated_at=wp.updated_at,
    )


async def list_waypoints(
    session: AsyncSession,
    *,
    viewer_account_id: Optional[int],
    viewer_role: Optional[str],
    dimension_key: Optional[str] = None,
    visibility: str = "all",
    q: Optional[str] = None,
    since_rev: int = 0,
    include_deleted: bool = False,
) -> list[WaypointItem]:
    """查询当前用户可见标点（严格隔离：他人 personal 标点绝不返回）。"""
    dim_map: dict[int, str] = {}
    dim_filter_id: Optional[int] = None
    if dimension_key is not None:
        dim = await get_dimension_by_key(session, dimension_key)
        if dim is None:
            return []
        dim_filter_id = dim.id
        dim_map[dim.id] = dim.dimension_key
    else:
        dims = (await session.execute(select(MapDimension))).scalars().all()
        dim_map = {d.id: d.dimension_key for d in dims}

    # 可见性安全谓词：public + shared + 仅本人的 personal
    if viewer_account_id is not None:
        vis_guard = or_(
            MapWaypoint.visibility.in_(["public", "shared"]),
            and_(
                MapWaypoint.visibility == "personal",
                MapWaypoint.owner_account_id == viewer_account_id,
            ),
        )
    else:
        vis_guard = MapWaypoint.visibility.in_(["public", "shared"])

    subscribed = literal(False)
    if viewer_account_id is not None:
        subscribed = and_(
            MapWaypoint.visibility == "shared",
            MapWaypoint.deleted_at.is_(None),
            MapWaypoint.owner_account_id != viewer_account_id,
            select(MapWaypointSubscription.waypoint_id)
            .where(
                MapWaypointSubscription.account_id == viewer_account_id,
                MapWaypointSubscription.waypoint_id == MapWaypoint.id,
            )
            .exists(),
        )
    stmt = select(MapWaypoint, subscribed).where(vis_guard)
    if dim_filter_id is not None:
        stmt = stmt.where(MapWaypoint.dimension_id == dim_filter_id)
    if not include_deleted:
        stmt = stmt.where(MapWaypoint.deleted_at.is_(None))
    if since_rev > 0:
        stmt = stmt.where(MapWaypoint.revision > since_rev)

    if visibility == "public":
        stmt = stmt.where(MapWaypoint.visibility == "public")
    elif visibility == "shared":
        stmt = stmt.where(MapWaypoint.visibility == "shared")
    elif visibility == "personal":
        if viewer_account_id is None:
            return []
        stmt = stmt.where(
            MapWaypoint.visibility == "personal",
            MapWaypoint.owner_account_id == viewer_account_id,
        )

    if q and q.strip():
        like_pat = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                MapWaypoint.name.ilike(like_pat),
                MapWaypoint.description.ilike(like_pat),
            )
        )

    stmt = stmt.order_by(MapWaypoint.visibility.asc(), MapWaypoint.updated_at.desc())
    rows = (await session.execute(stmt)).all()
    names = await _resolve_names(session, {wp.owner_account_id for wp, _ in rows})

    return [
        _waypoint_item(
            wp,
            dim_map.get(wp.dimension_id, "minecraft:overworld"),
            names.get(wp.owner_account_id, f"账号#{wp.owner_account_id}"),
            viewer_account_id,
            viewer_role,
            is_subscribed=is_subscribed,
        )
        for wp, is_subscribed in rows
    ]


async def create_waypoint(
    session: AsyncSession,
    account_id: int,
    role: str,
    body: WaypointCreateRequest,
) -> WaypointItem:
    dim = await get_or_create_dimension(session, body.dimension_key)
    if body.id is not None:
        dim = await _lock_dimension(session, dim.id)
        existing = await session.get(MapWaypoint, body.id)
        if existing is not None:
            same_content = (
                existing.dimension_id == dim.id
                and existing.owner_account_id == account_id
                and existing.deleted_at is None
                and existing.content_hash == _compute_waypoint_hash(
                    body.dimension_key,
                    body.visibility,
                    body.name,
                    body.x,
                    existing.y if body.y is None else body.y,
                    body.z,
                    body.color,
                    body.icon,
                    body.description,
                )
            )
            if not same_content:
                raise WorldMapWaypointConflict("标点编号不可用于本次创建")
            names = await _resolve_names(session, {account_id})
            return _waypoint_item(
                existing, dim.dimension_key, names.get(account_id, f"账号#{account_id}"), account_id, role
            )

    y = body.y
    if y is None:
        y = await _waypoint_surface_y(body.dimension_key, body.x, body.z)
    rev = await bump_dimension_revision(session, dim.id)
    now = _now_utc()
    wp_hash = _compute_waypoint_hash(
        body.dimension_key,
        body.visibility,
        body.name,
        body.x,
        y,
        body.z,
        body.color,
        body.icon,
        body.description,
    )
    stmt = (
        pg_insert(MapWaypoint)
        .values(
            id=body.id or uuid.uuid4(),
            dimension_id=dim.id,
            owner_account_id=account_id,
            visibility=body.visibility,
            name=body.name,
            x=body.x,
            y=y,
            z=body.z,
            color=body.color,
            icon=body.icon,
            description=body.description,
            content_hash=wp_hash,
            revision=rev,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_nothing(index_elements=[MapWaypoint.id])
        .returning(MapWaypoint)
    )
    wp = await session.scalar(stmt)
    if wp is None:
        raise WorldMapWaypointConflict("标点编号不可用于本次创建")
    names = await _resolve_names(session, {account_id})
    return _waypoint_item(
        wp, dim.dimension_key, names.get(account_id, f"账号#{account_id}"), account_id, role
    )


async def _get_waypoint_in_locked_dimension(
    session: AsyncSession,
    waypoint_id: uuid.UUID,
) -> tuple[MapWaypoint, MapDimension]:
    # 批量同步也先锁维度。拿到锁后重新读标点，按最新可见范围和坐标处理本次写入。
    dim = await session.scalar(
        select(MapDimension)
        .join(MapWaypoint, MapWaypoint.dimension_id == MapDimension.id)
        .where(MapWaypoint.id == waypoint_id, MapWaypoint.deleted_at.is_(None))
        .with_for_update(of=MapDimension)
    )
    if dim is None:
        raise WorldMapNotFound("waypoint not found")
    wp = await session.scalar(
        select(MapWaypoint)
        .where(
            MapWaypoint.id == waypoint_id,
            MapWaypoint.deleted_at.is_(None),
        )
        .execution_options(populate_existing=True)
    )
    if wp is None:
        raise WorldMapNotFound("waypoint not found")
    return wp, dim


async def update_waypoint(
    session: AsyncSession,
    waypoint_id: uuid.UUID,
    account_id: int,
    role: str,
    body: WaypointUpdateRequest,
    if_match: str | None = None,
) -> WaypointItem:
    wp, dim = await _get_waypoint_in_locked_dimension(session, waypoint_id)
    if wp.visibility == "personal" and wp.owner_account_id != account_id:
        # 不暴露他人个人标点存在性
        raise WorldMapNotFound("waypoint not found")
    if not _can_edit_waypoint(wp, account_id, role):
        raise WorldMapForbidden("forbidden to modify this waypoint")

    updates = {
        field: value for field, value in body.model_dump(exclude_unset=True).items()
        if value is not None or field in {"description", "y"}
    }
    # 管理员不能把他人公共标点改成 personal 藏进他人私人桶（仅本人可切 personal）
    if updates.get("visibility") == "personal" and wp.owner_account_id != account_id:
        raise WorldMapForbidden("only owner can switch waypoint to personal")
    _check_waypoint_version(wp, if_match)

    if "y" in updates and updates["y"] is None:
        x = body.x if body.x is not None else wp.x
        z = body.z if body.z is not None else wp.z
        updates["y"] = await _waypoint_surface_y(dim.dimension_key, x, z)

    content_hash = _compute_waypoint_hash(
        dim.dimension_key,
        updates.get("visibility", wp.visibility),
        updates.get("name", wp.name),
        updates.get("x", wp.x),
        updates.get("y", wp.y),
        updates.get("z", wp.z),
        updates.get("color", wp.color),
        updates.get("icon", wp.icon),
        updates.get("description", wp.description),
    )
    if content_hash != wp.content_hash:
        wp.revision = await bump_dimension_revision(session, dim.id)
        for field, value in updates.items():
            setattr(wp, field, value)
        wp.content_hash = content_hash
        wp.updated_at = _now_utc()
    await session.flush()

    names = await _resolve_names(session, {wp.owner_account_id})
    subscription = (
        await session.get(MapWaypointSubscription, (account_id, wp.id))
        if wp.visibility == "shared" and wp.owner_account_id != account_id
        else None
    )
    return _waypoint_item(
        wp,
        dim.dimension_key,
        names.get(wp.owner_account_id, f"账号#{wp.owner_account_id}"),
        account_id,
        role,
        is_subscribed=subscription is not None,
    )


async def delete_waypoint(
    session: AsyncSession,
    waypoint_id: uuid.UUID,
    account_id: int,
    role: str,
    if_match: str | None = None,
) -> None:
    wp, dim = await _get_waypoint_in_locked_dimension(session, waypoint_id)
    if wp.visibility == "personal" and wp.owner_account_id != account_id:
        raise WorldMapNotFound("waypoint not found")
    if not _can_edit_waypoint(wp, account_id, role):
        raise WorldMapForbidden("forbidden to delete this waypoint")
    _check_waypoint_version(wp, if_match)

    rev = await bump_dimension_revision(session, dim.id)
    now = _now_utc()
    wp.deleted_at = now
    wp.updated_at = now
    wp.revision = rev
    await session.flush()


async def set_waypoint_subscription(
    session: AsyncSession,
    waypoint_id: uuid.UUID,
    account_id: int,
    role: str,
    subscribed: bool,
) -> WaypointItem:
    wp, dim = await _get_waypoint_in_locked_dimension(session, waypoint_id)
    if wp.visibility == "personal" and wp.owner_account_id != account_id:
        raise WorldMapNotFound("waypoint not found")
    if wp.visibility != "shared" or wp.owner_account_id == account_id:
        raise WorldMapWaypointConflict("只能订阅其他玩家的共享标点")
    if subscribed:
        stmt = (
            pg_insert(MapWaypointSubscription)
            .values(account_id=account_id, waypoint_id=waypoint_id)
            .on_conflict_do_nothing()
        )
    else:
        stmt = delete(MapWaypointSubscription).where(
            MapWaypointSubscription.account_id == account_id,
            MapWaypointSubscription.waypoint_id == waypoint_id,
        )
    await session.execute(stmt)
    names = await _resolve_names(session, {wp.owner_account_id})
    return _waypoint_item(
        wp,
        dim.dimension_key,
        names.get(wp.owner_account_id, f"账号#{wp.owner_account_id}"),
        account_id,
        role,
        is_subscribed=subscribed,
    )


async def sync_waypoints_batch(
    session: AsyncSession,
    dimension_key: str,
    account_id: int,
    role: str,
    since_rev: int,
    upserts: list[WaypointSyncUpsertItem],
) -> tuple[int, int, int, list[WaypointItem]]:
    """兼容旧模组创建标点和拉取增量。已发布标点由带版本条件的 REST 操作管理。"""
    dim = await get_or_create_dimension(session, dimension_key)
    dim_locked = await _lock_dimension(session, dim.id)
    next_rev = dim_locked.head_revision + 1
    upserted = 0
    now = _now_utc()

    # 批内按 id 去重（最后一条胜出），防客户端重试带重复 UUID 撞主键 500
    dedup_upserts: list[WaypointSyncUpsertItem] = []
    by_id: dict[uuid.UUID, int] = {}
    for item in upserts:
        if item.id is not None:
            prev_idx = by_id.get(item.id)
            if prev_idx is not None:
                dedup_upserts[prev_idx] = item
                continue
            by_id[item.id] = len(dedup_upserts)
        dedup_upserts.append(item)

    if dedup_upserts:
        stmt = (
            pg_insert(MapWaypoint)
            .values([
                dict(
                    id=item.id or uuid.uuid4(),
                    dimension_id=dim_locked.id,
                    owner_account_id=account_id,
                    visibility=item.visibility,
                    name=item.name,
                    x=item.x,
                    y=item.y,
                    z=item.z,
                    color=item.color,
                    icon=item.icon,
                    description=item.description,
                    content_hash=_compute_waypoint_hash(
                        dim_locked.dimension_key,
                        item.visibility,
                        item.name,
                        item.x,
                        item.y,
                        item.z,
                        item.color,
                        item.icon,
                        item.description,
                    ),
                    revision=next_rev,
                    created_at=now,
                    updated_at=now,
                )
                for item in dedup_upserts
            ])
            .on_conflict_do_nothing(index_elements=[MapWaypoint.id])
            .returning(MapWaypoint.id)
        )
        upserted = len((await session.scalars(stmt)).all())

    if upserted > 0:
        dim_locked.head_revision = next_rev
        dim_locked.updated_at = now
    await session.flush()

    remote_changes = await list_waypoints(
        session,
        viewer_account_id=account_id,
        viewer_role=role,
        dimension_key=dim_locked.dimension_key,
        visibility="all",
        since_rev=since_rev,
        include_deleted=True,
    )
    return dim_locked.head_revision, upserted, 0, remote_changes


# ===========================================================================
# 定时渲染运行日志（render_runs）
# ===========================================================================


async def list_recent_render_runs(
    session: AsyncSession, limit: int = 10
) -> list[RenderRunBrief]:
    rows = (
        await session.execute(
            select(MapRenderRun)
            .order_by(MapRenderRun.started_at.desc(), MapRenderRun.id.desc())
            .limit(limit)
        )
    ).scalars().all()
    names = await _resolve_names(
        session,
        {r.triggered_by_account_id for r in rows if r.triggered_by_account_id is not None},
    )
    return [
        RenderRunBrief(
            id=r.id,
            trigger_reason=r.trigger_reason,  # type: ignore[arg-type]
            status=r.status,  # type: ignore[arg-type]
            triggered_by_name=(
                names.get(r.triggered_by_account_id)
                if r.triggered_by_account_id is not None
                else "定时调度器"
            ),
            chunks_processed=r.chunks_processed,
            tiles_updated=r.tiles_updated,
            new_versions_created=r.new_versions_created,
            error_message=r.error_message,
            started_at=r.started_at,
            finished_at=r.finished_at,
        )
        for r in rows
    ]


async def list_pending_pyramid_tiles(
    session: AsyncSession, dimension_id: int
) -> set[tuple[int, int]]:
    """找回中断前已提交的 z=-1 瓦片中，父级尚未生成或版本落后的坐标。"""
    # 与算图采用相同的算术右移，负奇数坐标也向下取整。
    result = await session.execute(
        text("""
            SELECT child.tx, child.ty
            FROM worldmap.tiles AS child
            LEFT JOIN worldmap.tiles AS parent
              ON parent.dimension_id = child.dimension_id AND parent.z = -2
             AND parent.tx = (child.tx >> 1) AND parent.ty = (child.ty >> 1)
            WHERE child.dimension_id = :dimension_id AND child.z = -1
              AND (parent.id IS NULL OR child.revision > parent.revision)
        """),
        {"dimension_id": dimension_id},
    )
    return {(tx, ty) for tx, ty in result}


async def load_render_rows(session: AsyncSession, dimension_id: int) -> list[RenderRow]:
    """按游标分批读取渲染快照，时间由 PG 直接转成 UTC 微秒，不创建区块 ORM 实例。"""
    query = text("""
        SELECT id, cx, cz, revision,
               CAST(extract(epoch FROM first_lit_at) * 1000000 AS bigint),
               CAST(extract(epoch FROM last_contributed_at) * 1000000 AS bigint),
               CAST(extract(epoch FROM last_rendered_at) * 1000000 AS bigint),
               first_contributor_account_id, last_contributor_account_id, dirty
        FROM worldmap.lit_chunks WHERE dimension_id = :dimension_id
    """)
    result = await session.stream(query, {"dimension_id": dimension_id})
    rows: list[RenderRow] = []
    try:
        async for batch in result.partitions(8192):
            rows.extend(map(tuple, batch))
    finally:
        await result.close()
    return rows


async def mark_stale_chunks(
    session: AsyncSession,
    dimension_id: int,
    changes: list[tuple[int, int, datetime]],
) -> None:
    """按 (区块 id, 快照版本, 存档时间) 标记存档变更，不覆盖扫描期间的新上报。"""
    if not changes:
        return
    ids, revisions, times = zip(*changes)
    await session.execute(
        text("""
            UPDATE worldmap.lit_chunks AS c
            SET dirty = true, last_contributed_at = greatest(c.last_contributed_at, r.ts)
            FROM unnest(
                CAST(:ids AS bigint[]), CAST(:revisions AS bigint[]), CAST(:times AS timestamptz[])
            ) AS r(id, revision, ts)
            WHERE c.dimension_id = :dimension_id AND c.id = r.id AND c.revision = r.revision
        """),
        dict(dimension_id=dimension_id, ids=ids, revisions=revisions, times=times),
    )


async def mark_batch_chunks_rendered(
    session: AsyncSession,
    dimension_id: int,
    chunk_ids: list[int],
    revisions: list[int],
    rendered_at: datetime,
) -> None:
    """按区块精确匹配快照版本。一次写入整批，不在 Python 中同步遍历 ORM 会话。"""
    if len(chunk_ids) != len(revisions):
        raise ValueError("区块 ID 和版本数量必须相同")
    if not chunk_ids:
        return
    await session.execute(
        text("""
            UPDATE worldmap.lit_chunks AS c
            SET dirty = false, last_rendered_at = :rendered_at
            FROM unnest(CAST(:ids AS bigint[]), CAST(:revisions AS bigint[])) AS r(id, revision)
            WHERE c.dimension_id = :dimension_id AND c.id = r.id AND c.revision = r.revision
        """),
        dict(
            dimension_id=dimension_id, ids=chunk_ids,
            revisions=revisions, rendered_at=rendered_at,
        ),
    )


# ===========================================================================
# 版本逆向 Diff 查询、存储统计与过期版本自动清理（Auto-GC）
# ===========================================================================


async def get_tile_version_row(
    session: AsyncSession, tile_id: int, version_no: int
) -> Optional[MapTileVersion]:
    return (
        await session.execute(
            select(MapTileVersion).where(
                MapTileVersion.tile_id == tile_id,
                MapTileVersion.version_no == version_no,
            )
        )
    ).scalar_one_or_none()


async def get_tile_version_chain(
    session: AsyncSession,
    dimension_key: str,
    z: int,
    tx: int,
    ty: int,
    target_version_no: int,
) -> list[MapTileVersion]:
    """返回从 ``target_version_no`` 向上直到最近 ``storage_kind='full'`` 锚点的版本链（升序）。"""
    dim = await get_dimension_by_key(session, dimension_key)
    if dim is None:
        return []
    rows = (
        await session.execute(
            select(MapTileVersion)
            .where(
                MapTileVersion.dimension_id == dim.id,
                MapTileVersion.z == z,
                MapTileVersion.tx == tx,
                MapTileVersion.ty == ty,
                MapTileVersion.version_no >= target_version_no,
            )
            .order_by(MapTileVersion.version_no.asc())
        )
    ).scalars().all()
    if not rows or rows[0].version_no != target_version_no:
        return []

    chain: list[MapTileVersion] = []
    for row in rows:
        chain.append(row)
        if row.storage_kind == "full":
            break
    return chain


async def get_storage_stats(session: AsyncSession) -> WorldMapStorageStats:
    """汇总当前版本表的全图/Diff 数量与磁盘占用字节。"""
    rows = (
        await session.execute(
            select(
                MapTileVersion.storage_kind,
                func.count(MapTileVersion.id),
                func.coalesce(func.sum(MapTileVersion.file_size_bytes), 0),
            ).group_by(MapTileVersion.storage_kind)
        )
    ).all()
    full_cnt = 0
    delta_cnt = 0
    total_bytes = 0
    for kind, cnt, sz in rows:
        if kind == "reverse_delta":
            delta_cnt += int(cnt)
        else:
            full_cnt += int(cnt)
        total_bytes += int(sz or 0)
    return WorldMapStorageStats(
        total_versions=full_cnt + delta_cnt,
        full_versions=full_cnt,
        delta_versions=delta_cnt,
        total_bytes=total_bytes,
    )


async def prune_expired_tile_versions(
    session: AsyncSession,
    *,
    retention_count: int,
    retention_days: int,
) -> tuple[int, set[str]]:
    """按数量上限与天数上限清理过期历史版本行，严禁删除当前生效 HEAD 版本。

    逆向 Diff（新→旧）保证裁掉最旧尾部版本绝不破坏任何保留中较新版本的还原链。
    返回 ``(versions_pruned, candidate_file_paths)``。
    """
    cutoff = _now_utc() - timedelta(days=max(1, retention_days))
    keep_n = max(1, retention_count)

    tiles = (await session.execute(select(MapTile.id, MapTile.version_no))).all()
    active_ver_by_tile = {int(tid): int(vno) for tid, vno in tiles}

    all_vers = (
        await session.execute(
            select(
                MapTileVersion.id,
                MapTileVersion.tile_id,
                MapTileVersion.version_no,
                MapTileVersion.created_at,
                MapTileVersion.file_path,
            ).order_by(MapTileVersion.tile_id.asc(), MapTileVersion.version_no.desc())
        )
    ).all()

    doomed_ids: list[int] = []
    candidate_paths: set[str] = set()
    rank_by_tile: dict[int, int] = {}

    for vid, tid, vno, created_at, file_path in all_vers:
        rank = rank_by_tile.get(tid, 0) + 1
        rank_by_tile[tid] = rank
        # 绝不删除当前生效版本
        if active_ver_by_tile.get(tid) == vno:
            continue
        if rank > keep_n or created_at < cutoff:
            doomed_ids.append(int(vid))
            candidate_paths.add(str(file_path))

    if doomed_ids:
        await session.execute(
            delete(MapTileVersion).where(MapTileVersion.id.in_(doomed_ids))
        )
        await session.flush()

    return len(doomed_ids), candidate_paths


async def find_unreferenced_file_paths(
    session: AsyncSession, candidate_paths: set[str]
) -> list[str]:
    """二阶段引用计数核验：仅返回在 ``tiles`` 与 ``tile_versions`` 均已零引用的路径。"""
    if not candidate_paths:
        return []
    cand_list = list(candidate_paths)
    ref_tiles = set(
        (
            await session.execute(
                select(MapTile.file_path).where(MapTile.file_path.in_(cand_list))
            )
        ).scalars().all()
    )
    ref_versions = set(
        (
            await session.execute(
                select(MapTileVersion.file_path).where(
                    MapTileVersion.file_path.in_(cand_list)
                )
            )
        ).scalars().all()
    )
    still_used = ref_tiles | ref_versions
    return sorted(candidate_paths - still_used)
