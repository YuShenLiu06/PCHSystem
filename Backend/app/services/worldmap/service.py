"""全服世界地图业务编排与固定周期覆盖调度器（worldmap service）。

核心能力：
1. ``run_render_cycle``：
   - 扫描待渲染的已点亮区块（含：新点亮、收到更新时间戳覆盖、或服务器 ``.mca`` 文件时间戳更新的已点亮区块）。
   - 若管理员显式指定 ``discover_from_world=True``，可从服务器 ``MC_WORLD_ROOT`` 发现已生成区块并点亮。
   - API 管理互斥与进度，独立工作进程执行扫描、规划、算图和写回。
   - 先 CAS 原子写盘（``MAP_DATA_ROOT``），再在 DB 行锁内切指针 + 追加 ``tile_versions``；
     commit 失败自动清理本次新建孤儿文件并回滚。
   - 自动级联重算 ``z-1 .. z-4`` 四叉树金字塔父瓦片。
2. ``rollback_tile``：
   - 将指定瓦片回滚至历史 ``target_version_no``（生成新版本号指向历史不可变磁盘文件），
     若是 ``z0`` 瓦片同步刷新父级金字塔。
3. ``WorldMapScheduler``：
   - 挂接 FastAPI lifespan，按 ``worldmap.refresh_interval_seconds`` 固定周期后台执行
     最新时间覆盖渲染，并暴露 ``next_scheduled_at`` 供前端展示倒计时/下次刷新时间。
"""
from __future__ import annotations

import asyncio
import gc
import logging
import multiprocessing as mp
import os
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import async_session_factory
from app.models.worldmap import MapDimension, MapRenderRun, MapTile, MapTileVersion
from app.repositories import worldmap_repo
from app.schemas.worldmap import (
    ChunkReportItem,
    RenderProgressResponse,
    RenderRunBrief,
    TileRollbackResponse,
    TileTriggerReason,
    WorldMapGcResponse,
)
from app.services.worldmap import render_worker
from app.services.worldmap.tile_plan import (
    RenderRow, TilePlan, from_epoch_us, plan_tiles_python, to_epoch_us,
)
from app.services.worldmap.anvil_renderer import (
    PYRAMID_MIN_Z,
    clear_webp_cache,
    encode_reverse_delta_png,
    list_available_world_chunks,
    read_mca_chunk_timestamps_batch,
    reconstruct_reverse_delta_chain,
    render_parent_tile_png,
    render_z0_tile_png,
    resolve_region_dir,
)
from app.services.worldmap.mod_colors import default_resolver as mod_color_resolver
from app.services.worldmap.rust_bridge import (
    LegacyRenderer,
    find_rust_renderer_bin,
    plan_tiles_rust,
    render_parent_batch_rust,
    render_z0_batch_rust,
)
from app.services.worldmap.storage import (
    MapDataNotConfigured,
    cleanup_stale_tmp_files,
    delete_unreferenced_tile_files,
    read_tile_bytes,
    write_tile_cas,
)

logger = logging.getLogger(__name__)

# 逆向像素 Diff 关键帧步长（v1 / v11 / v21 ... 保留全图，避免历史还原链过长）
DELTA_KEYFRAME_INTERVAL = 10

# 限制回退线程模式并发 CPU 瓦片渲染任务数（防多玩家/大批量刷新打满容器 CPU）
_RENDER_SEMAPHORE = asyncio.Semaphore(4)
# 单进程渲染周期串行锁（防止定时周期与手动触发重叠写同批次）
_CYCLE_LOCK = asyncio.Lock()

# 模块加载时的原始渲染/写盘函数引用：若测试 monkeypatch 了其中任一函数，
# 自动回退 asyncio.to_thread 以保持测试桩可见，生产环境则走独立 spawn 子进程池。
_DEFAULT_RENDER_Z0 = render_z0_tile_png
_DEFAULT_RENDER_PARENT = render_parent_tile_png
_DEFAULT_WRITE_TILE_CAS = write_tile_cas


def _native_pipeline() -> bool:
    return (
        render_z0_tile_png is _DEFAULT_RENDER_Z0
        and render_parent_tile_png is _DEFAULT_RENDER_PARENT
        and write_tile_cas is _DEFAULT_WRITE_TILE_CAS
    )


def _init_render_worker() -> None:
    """子进程初始化：降低 CPU 调度优先级，避免后台全量渲染抢占同机 MC 服与主事件循环。"""
    try:
        os.nice(10)
    except (AttributeError, OSError):
        pass


def _render_and_write_z0_worker(
    mc_world_root: str,
    map_data_root: str,
    mc_mods_root: str,
    dim_key: str,
    tx: int,
    ty: int,
    coords: list[tuple[int, int]],
) -> tuple[int, int, str, str, bool, int, int, Optional[datetime]]:
    """在独立子进程中完成单张 z0 瓦片渲染与 CAS 落盘，仅回传轻量元数据避免大字节跨进程拷贝。"""
    png_bytes, mca_cnt, mca_ts = render_z0_tile_png(
        mc_world_root,
        dim_key,
        tx,
        ty,
        coords,
        map_data_root=map_data_root,
        mc_mods_root=mc_mods_root,
    )
    rel_path, content_hash, created_new = write_tile_cas(
        map_data_root,
        dim_key,
        0,
        tx,
        ty,
        png_bytes,
    )
    return (
        tx,
        ty,
        rel_path,
        content_hash,
        created_new,
        len(png_bytes),
        mca_cnt,
        mca_ts,
    )


def _render_and_write_parent_worker(
    map_data_root: str,
    dim_key: str,
    parent_z: int,
    ptx: int,
    pty: int,
    quadrant_paths: dict[tuple[int, int], str],
) -> Optional[tuple[int, int, str, str, bool, int]]:
    """在独立子进程中读取子瓦片、合成父级金字塔瓦片并 CAS 落盘。"""
    quadrants: dict[tuple[int, int], bytes] = {}
    for q_coord, rel_path in quadrant_paths.items():
        raw = read_tile_bytes(map_data_root, rel_path)
        if raw is not None:
            quadrants[q_coord] = raw
    if not quadrants:
        return None
    parent_png = render_parent_tile_png(quadrants)
    rel_path, content_hash, created_new = write_tile_cas(
        map_data_root,
        dim_key,
        parent_z,
        ptx,
        pty,
        parent_png,
    )
    return (ptx, pty, rel_path, content_hash, created_new, len(parent_png))


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _mark_changed_mca(
    world_root: str, dim_key: str, rows: list[RenderRow]
) -> list[tuple[int, int, datetime]]:
    """对已渲染且干净的区块核对文件头，就地更新规划快照，并返回有版本保护的写入条件。"""
    region_dir = resolve_region_dir(world_root, dim_key)
    if region_dir is None:
        return []
    rendered = {
        (row[1], row[2]): from_epoch_us(row[6])
        for row in rows if not row[9] and row[6] is not None
    }
    timestamps = read_mca_chunk_timestamps_batch(
        region_dir, rendered, min_rendered_by_coord=rendered
    )
    if not timestamps:
        return []
    changes = []
    for index, row in enumerate(rows):
        key = row[1], row[2]
        ts = timestamps.get(key)
        if ts is not None and ts > rendered[key]:
            changes.append((row[0], row[3], ts))
            rows[index] = (*row[:5], max(row[5], to_epoch_us(ts)), *row[6:9], True)
    return changes


async def _plan_dimension(
    session: AsyncSession, dim_id: int, dim_key: str, world_root: str,
    *, discover: bool, account_id: int | None, force: bool,
    rust_bin: str | None, workers: int,
) -> list[TilePlan]:
    """发现与时间戳变更分段提交。读取完标量快照即关闭事务，规划和算图期间不持锁。"""
    page_size = 8192
    if discover and world_root:
        found = await asyncio.to_thread(list_available_world_chunks, world_root, dim_key)
        for start in range(0, len(found), page_size):
            items = [
                ChunkReportItem(cx=cx, cz=cz, observed_at=ts)
                for cx, cz, ts in found[start:start + page_size]
            ]
            await worldmap_repo.report_lit_chunks(session, dim_key, account_id, items)
            await session.commit()
        del found

    rows = await worldmap_repo.load_render_rows(session, dim_id)
    await session.commit()
    if not rows:
        return []
    if world_root:
        changes = await asyncio.to_thread(_mark_changed_mca, world_root, dim_key, rows)
        for start in range(0, len(changes), page_size):
            await worldmap_repo.mark_stale_chunks(session, dim_id, changes[start:start + page_size])
            await session.commit()
        del changes

    if rust_bin is not None:
        return await plan_tiles_rust(rust_bin, rows=rows, force=force, workers=workers)
    return await asyncio.to_thread(plan_tiles_python, rows, force=force)


async def _maybe_compact_previous_version(
    session: AsyncSession,
    map_data_root: str,
    dimension_key: str,
    tile: MapTile,
    new_full_png: Optional[bytes],
    *,
    enable_pixel_delta: bool,
    created_files: list[str],
    obsolete_candidates: set[str],
) -> None:
    """将刚被覆盖的上一版本 ``v(n-1)`` 压缩为相对 ``v(n)`` 的逆向 RGBA XOR Diff PNG。

    不变量：
    - 关键帧（``(version_no - 1) % DELTA_KEYFRAME_INTERVAL == 0``，即 v1/v11/v21...）保留全图。
    - 仅当 Diff 体积严格小于原全图时才替换，确保绝不倒涨磁盘占用。
    - 原全图路径加入 ``obsolete_candidates``，延后至事务提交成功且确认 DB 零引用后才删盘。
    """
    if not enable_pixel_delta or tile.version_no < 2:
        return
    prev_version_no = tile.version_no - 1
    if (prev_version_no - 1) % DELTA_KEYFRAME_INTERVAL == 0:
        return

    prev_ver = await worldmap_repo.get_tile_version_row(session, tile.id, prev_version_no)
    if prev_ver is None or prev_ver.storage_kind != "full":
        return
    if prev_ver.file_path == tile.file_path:
        return

    if new_full_png is None:
        new_full_png = await asyncio.to_thread(read_tile_bytes, map_data_root, tile.file_path)
        if new_full_png is None:
            return

    old_png = await asyncio.to_thread(read_tile_bytes, map_data_root, prev_ver.file_path)
    if old_png is None:
        return

    try:
        delta_png, changed_px = await asyncio.to_thread(
            encode_reverse_delta_png, old_png, new_full_png
        )
    except Exception as exc:
        logger.warning(
            "reverse delta encode skipped for tile (%s,%s,%s) v%s: %s",
            tile.z,
            tile.tx,
            tile.ty,
            prev_version_no,
            exc,
        )
        return

    if len(delta_png) >= len(old_png):
        return

    delta_rel, _, created_delta = await asyncio.to_thread(
        write_tile_cas,
        map_data_root,
        dimension_key,
        tile.z,
        tile.tx,
        tile.ty,
        delta_png,
        filename_prefix="d_",
    )
    if created_delta:
        created_files.append(delta_rel)

    old_path = prev_ver.file_path
    prev_ver.file_path = delta_rel
    prev_ver.storage_kind = "reverse_delta"
    prev_ver.changed_pixels = changed_px
    prev_ver.file_size_bytes = len(delta_png)
    await session.flush()
    obsolete_candidates.add(old_path)


async def _cleanup_unreferenced_candidates(
    session: AsyncSession,
    map_data_root: str,
    candidates: set[str],
    *,
    grace_seconds: int = 0,
) -> tuple[int, int]:
    """在事务提交后检查引用计数，安全删除已彻底失引的旧版本文件。"""
    if not candidates:
        return 0, 0
    unreferenced = await worldmap_repo.find_unreferenced_file_paths(session, candidates)
    await session.commit()  # 文件操作和下一批算图不占用读事务
    if not unreferenced:
        return 0, 0
    return await asyncio.to_thread(
        delete_unreferenced_tile_files,
        map_data_root,
        unreferenced,
        grace_seconds=grace_seconds,
    )


async def _cleanup_failed_batch(
    session: AsyncSession, root: str, files: list[str]
) -> None:
    # 提交响应丢失时，数据库可能已提交。只有引用检查成功后才允许清理文件。
    try:
        await _cleanup_unreferenced_candidates(session, root, set(files))
    except Exception:
        logger.exception("无法确认孤立瓦片，保留文件")
        await session.rollback()


async def load_tile_png(
    session: AsyncSession,
    map_data_root: str,
    dimension_key: str,
    z: int,
    tx: int,
    ty: int,
    *,
    version_no: Optional[int] = None,
) -> Optional[tuple[bytes, str, int, str, str]]:
    """读取瓦片完整 PNG 字节（若历史版本为 ``reverse_delta`` 则沿逆向链无损还原）。

    返回 ``(png_bytes, content_hash, version_no, file_path, storage_kind)``，不存在返回 ``None``。
    """
    if version_no is None:
        record = await worldmap_repo.get_tile_file_record(
            session, dimension_key, z, tx, ty, version_no=None
        )
        if record is None:
            return None
        file_path, content_hash, cur_ver = record
        data = await asyncio.to_thread(read_tile_bytes, map_data_root, file_path)
        if data is None:
            return None
        return data, content_hash, cur_ver, file_path, "full"

    chain = await worldmap_repo.get_tile_version_chain(
        session, dimension_key, z, tx, ty, version_no
    )
    if not chain:
        return None
    target = chain[0]
    if target.storage_kind == "full":
        data = await asyncio.to_thread(read_tile_bytes, map_data_root, target.file_path)
        if data is None:
            return None
        return data, target.content_hash, target.version_no, target.file_path, "full"

    anchor = chain[-1]
    if anchor.storage_kind != "full":
        return None

    anchor_bytes = await asyncio.to_thread(read_tile_bytes, map_data_root, anchor.file_path)
    if anchor_bytes is None:
        return None

    # 链是 [target(v_k), v_{k+1}, ..., anchor(v_m)]；逆向还原顺序为 v_{m-1} -> ... -> v_k
    deltas_newer_to_older: list[bytes] = []
    for step in reversed(chain[:-1]):
        delta_raw = await asyncio.to_thread(read_tile_bytes, map_data_root, step.file_path)
        if delta_raw is None:
            return None
        deltas_newer_to_older.append(delta_raw)

    reconstructed = await asyncio.to_thread(
        reconstruct_reverse_delta_chain, anchor_bytes, deltas_newer_to_older
    )
    return (
        reconstructed,
        target.content_hash,
        target.version_no,
        target.file_path,
        "reverse_delta",
    )


async def _rebuild_pyramid_ancestors(
    session: AsyncSession,
    map_data_root: str,
    dim: MapDimension,
    updated_z0_coords: set[tuple[int, int]],
    *,
    contributor_account_id: Optional[int],
    trigger_reason: TileTriggerReason,
    source_timestamp: datetime,
    revision: int,
    created_files: list[str],
    obsolete_candidates: set[str],
    enable_pixel_delta: bool = True,
    note: Optional[str] = None,
    start_child_z: int = 0,
    stop_parent_z: int = PYRAMID_MIN_Z,
    render_pool: Optional[ProcessPoolExecutor] = None,
    rust_bin: Optional[str] = None,
    rust_workers: int = 0,
) -> tuple[int, int]:
    """根据本轮变更的 ``start_child_z`` 坐标，逐级更新至 ``stop_parent_z`` 父级瓦片。"""
    tiles_updated = 0
    versions_created = 0
    current_level_coords = set(updated_z0_coords)
    loop = asyncio.get_running_loop()

    for child_z in range(start_child_z, stop_parent_z, -1):
        parent_z = child_z - 1
        parent_coords = {(tx >> 1, ty >> 1) for tx, ty in current_level_coords}
        if not parent_coords:
            break
        next_level_coords: set[tuple[int, int]] = set()

        # 先批量收集本层全部待合成父瓦片的子图路径与区块计数
        parent_jobs: list[tuple[int, int, dict[tuple[int, int], str], int]] = []
        for ptx, pty in sorted(parent_coords):
            child_tx_min, child_tx_max = ptx * 2, ptx * 2 + 1
            child_ty_min, child_ty_max = pty * 2, pty * 2 + 1
            children = (
                await session.execute(
                    select(MapTile).where(
                        MapTile.dimension_id == dim.id,
                        MapTile.z == child_z,
                        MapTile.tx >= child_tx_min,
                        MapTile.tx <= child_tx_max,
                        MapTile.ty >= child_ty_min,
                        MapTile.ty <= child_ty_max,
                    )
                )
            ).scalars().all()
            if not children:
                continue
            quadrant_paths: dict[tuple[int, int], str] = {}
            total_chunks = 0
            for ch in children:
                quadrant_paths[(ch.tx - child_tx_min, ch.ty - child_ty_min)] = ch.file_path
                total_chunks += ch.lit_chunk_count
            if quadrant_paths:
                parent_jobs.append((ptx, pty, quadrant_paths, total_chunks))

        if not parent_jobs:
            break

        # 并行合成父瓦片并 CAS 写盘（优先 Rust 原生引擎，其次 Python 多进程池，最后回退线程）
        rendered_parents: list[tuple[int, int, str, str, bool, int, int]] = []
        if rust_bin is not None:
            rendered_parents = await render_parent_batch_rust(
                rust_bin,
                map_data_root=map_data_root,
                dimension_key=dim.dimension_key,
                parent_z=parent_z,
                workers=rust_workers,
                parent_jobs=parent_jobs,
            )
        elif render_pool is not None:
            futs = [
                (
                    total_chunks,
                    loop.run_in_executor(
                        render_pool,
                        _render_and_write_parent_worker,
                        map_data_root,
                        dim.dimension_key,
                        parent_z,
                        ptx,
                        pty,
                        quadrant_paths,
                    ),
                )
                for ptx, pty, quadrant_paths, total_chunks in parent_jobs
            ]
            for total_chunks, fut in futs:
                res = await fut
                if res is not None:
                    r_ptx, r_pty, rel_path, content_hash, created_new, size_bytes = res
                    rendered_parents.append(
                        (r_ptx, r_pty, rel_path, content_hash, created_new, size_bytes, total_chunks)
                    )
        else:
            for ptx, pty, quadrant_paths, total_chunks in parent_jobs:
                quadrants: dict[tuple[int, int], bytes] = {}
                for q_coord, rel_path in quadrant_paths.items():
                    raw = await asyncio.to_thread(read_tile_bytes, map_data_root, rel_path)
                    if raw is not None:
                        quadrants[q_coord] = raw
                if not quadrants:
                    continue
                async with _RENDER_SEMAPHORE:
                    parent_png = await asyncio.to_thread(render_parent_tile_png, quadrants)
                rel_path, content_hash, created_new = await asyncio.to_thread(
                    write_tile_cas,
                    map_data_root,
                    dim.dimension_key,
                    parent_z,
                    ptx,
                    pty,
                    parent_png,
                )
                rendered_parents.append(
                    (ptx, pty, rel_path, content_hash, created_new, len(parent_png), total_chunks)
                )

        for ptx, pty, rel_path, content_hash, created_new, size_bytes, total_chunks in rendered_parents:
            if created_new:
                created_files.append(rel_path)

            parent_tile, ver_created = await worldmap_repo.upsert_tile_and_version(
                session,
                dimension_id=dim.id,
                z=parent_z,
                tx=ptx,
                ty=pty,
                file_path=rel_path,
                content_hash=content_hash,
                lit_chunk_count=total_chunks,
                contributor_account_id=contributor_account_id,
                trigger_reason=trigger_reason,
                source_timestamp=source_timestamp,
                revision=revision,
                note=note,
                file_size_bytes=size_bytes,
            )
            tiles_updated += 1
            if ver_created:
                versions_created += 1
                await _maybe_compact_previous_version(
                    session,
                    map_data_root,
                    dim.dimension_key,
                    parent_tile,
                    None,
                    enable_pixel_delta=enable_pixel_delta,
                    created_files=created_files,
                    obsolete_candidates=obsolete_candidates,
                )
            next_level_coords.add((ptx, pty))

        current_level_coords = next_level_coords

    return tiles_updated, versions_created


RENDER_BATCH_SIZE = 32

_RENDER_PROGRESS = RenderProgressResponse()
_BACKGROUND_RENDER_TASK: Optional[asyncio.Task[None]] = None


def get_render_progress() -> RenderProgressResponse:
    """返回当前进程内实时渲染进度快照。"""
    return _RENDER_PROGRESS.model_copy()


class RenderBusy(Exception):
    """已有任务在运行，不把它误报成刚提交的新任务。"""


def start_background_render(
    *,
    triggered_by_account_id: Optional[int] = None,
    triggered_by_name: Optional[str] = None,
    dimension_key: Optional[str] = None,
    force: bool = False,
    discover_from_world: bool = False,
) -> RenderRunBrief:
    """异步在后台启动一次手动渲染并立即返回运行态（防止大存档 30s HTTP 超时）。"""
    global _BACKGROUND_RENDER_TASK, _RENDER_PROGRESS
    settings = get_settings()
    if not settings.map_data_root or not settings.map_data_root.strip():
        raise MapDataNotConfigured("map_data_root is not configured")

    now = _now_utc()
    if _RENDER_PROGRESS.running or (_BACKGROUND_RENDER_TASK and not _BACKGROUND_RENDER_TASK.done()):
        raise RenderBusy("已有地图渲染任务正在运行，请等待当前任务完成")
    _RENDER_PROGRESS = RenderProgressResponse(
        running=True,
        phase="scanning",
        current_dimension=dimension_key,
        started_at=now,
    )

    async def _runner() -> None:
        try:
            async with async_session_factory() as bg_session:
                await run_render_cycle(
                    bg_session,
                    trigger_reason="manual",
                    triggered_by_account_id=triggered_by_account_id,
                    dimension_key=dimension_key,
                    force=force,
                    discover_from_world=discover_from_world,
                )
        except Exception as exc:
            logger.warning("background worldmap render failed: %s", exc)

    _BACKGROUND_RENDER_TASK = asyncio.create_task(_runner(), name="worldmap-manual-render")

    return RenderRunBrief(
        id=0,
        trigger_reason="manual",
        status="running",
        triggered_by_name=triggered_by_name,
        chunks_processed=_RENDER_PROGRESS.chunks_processed,
        tiles_updated=_RENDER_PROGRESS.tiles_updated,
        new_versions_created=_RENDER_PROGRESS.new_versions_created,
        started_at=_RENDER_PROGRESS.started_at or now,
    )


async def run_render_cycle(
    session: AsyncSession,
    *,
    trigger_reason: Literal["scheduled", "manual"] = "scheduled",
    triggered_by_account_id: Optional[int] = None,
    dimension_key: Optional[str] = None,
    force: bool = False,
    discover_from_world: bool = False,
    batch_size: int = RENDER_BATCH_SIZE,
) -> RenderRunBrief:
    """API 只在本进程中调度。手动、同步等待、定时任务和 GC 共用同一个互斥锁。"""
    global _RENDER_PROGRESS
    if not get_settings().map_data_root.strip():
        raise MapDataNotConfigured("map_data_root is not configured")
    kwargs = dict(
        trigger_reason=trigger_reason, triggered_by_account_id=triggered_by_account_id,
        dimension_key=dimension_key, force=force, discover_from_world=discover_from_world,
        batch_size=batch_size,
    )
    if not _native_pipeline():
        # 仅用于注入测试渲染器。独立解释器无法继承这些进程内替身。
        return await _run_render_cycle_local(session, **kwargs)

    def receive(progress: RenderProgressResponse) -> None:
        global _RENDER_PROGRESS
        _RENDER_PROGRESS = progress

    async with _CYCLE_LOCK:
        _RENDER_PROGRESS = RenderProgressResponse(
            running=True, phase="scanning", current_dimension=dimension_key, started_at=_now_utc()
        )
        try:
            return await render_worker.run_in_worker(on_progress=receive, **kwargs)
        except (Exception, asyncio.CancelledError) as exc:
            if _RENDER_PROGRESS.phase != "failed":
                _RENDER_PROGRESS.running = False
                _RENDER_PROGRESS.phase = "failed"
                _RENDER_PROGRESS.finished_at = _now_utc()
                _RENDER_PROGRESS.error_message = str(exc)[:500] or "渲染已取消"
            raise


async def stop_background_render() -> None:
    """服务退出时主动回收本次手动任务及其子进程组。"""
    task = _BACKGROUND_RENDER_TASK
    if task is not None and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def _run_render_cycle_local(
    session: AsyncSession,
    *,
    trigger_reason: Literal["scheduled", "manual"] = "scheduled",
    triggered_by_account_id: Optional[int] = None,
    dimension_key: Optional[str] = None,
    force: bool = False,
    discover_from_world: bool = False,
    on_run_started: Callable[[int], None] | None = None,
    batch_size: int = RENDER_BATCH_SIZE,
) -> RenderRunBrief:
    """执行一次全服地图渲染与按最新时间覆盖周期（公平排队 + 分批提交防锁死与热点饥饿）。"""
    settings = get_settings()
    if not settings.map_data_root or not settings.map_data_root.strip():
        raise MapDataNotConfigured("map_data_root is not configured")
    effective_batch_size = max(1, batch_size)

    async with _CYCLE_LOCK:
        global _RENDER_PROGRESS
        run_started = _now_utc()
        _RENDER_PROGRESS = RenderProgressResponse(
            running=True,
            phase="scanning",
            current_dimension=dimension_key,
            started_at=run_started,
        )
        run_row = MapRenderRun(
            trigger_reason=trigger_reason,
            status="running",
            triggered_by_account_id=triggered_by_account_id,
            started_at=run_started,
        )
        session.add(run_row)
        await session.flush()
        run_row_id = run_row.id
        if on_run_started is not None:
            on_run_started(run_row_id)
        await session.commit()

        batch_created_files: list[str] = []
        total_chunks_processed = 0
        total_tiles_updated = 0
        total_versions_created = 0

        try:
            map_settings = await worldmap_repo.get_settings_snapshot(session)
            dims = (
                [await worldmap_repo.get_or_create_dimension(session, dimension_key)]
                if dimension_key
                else await worldmap_repo.ensure_default_dimensions(session)
            )
            dim_refs = [(d.id, d.dimension_key) for d in dims]
            await session.commit()
            rust_bin = None
            if _native_pipeline() and map_settings.render_engine in ("auto", "rust"):
                rust_bin = find_rust_renderer_bin(settings.worldmap_rust_bin)
                if rust_bin is None and map_settings.render_engine == "rust":
                    logger.warning("未找到 Rust 地图引擎，回退 Python 多进程")
            if rust_bin is not None and map_settings.render_engine == "auto":
                # 用空任务探测，避免旧引擎在读取百万行后才报协议不匹配。
                try:
                    await plan_tiles_rust(rust_bin, rows=[], force=False, workers=1)
                except LegacyRenderer:
                    logger.warning("旧版 Rust 引擎缺少 plan 模式，自动使用 Python 多进程")
                    rust_bin = None
            workers = render_worker.render_parallelism(
                settings.worldmap_render_workers, rust=rust_bin is not None
            )
            use_multiprocess = _native_pipeline() and rust_bin is None
            for dim_id, dim_key in dim_refs:
                _RENDER_PROGRESS.current_dimension = dim_key
                _RENDER_PROGRESS.phase = "scanning"
                plans = await _plan_dimension(
                    session, dim_id, dim_key, settings.mc_world_root,
                    discover=discover_from_world, account_id=triggered_by_account_id,
                    force=force, rust_bin=rust_bin, workers=workers,
                )
                dim_updated_z1 = await worldmap_repo.list_pending_pyramid_tiles(session, dim_id)
                await session.commit()
                if not plans and not dim_updated_z1:
                    continue
                _RENDER_PROGRESS.phase = "rendering"
                _RENDER_PROGRESS.total_tiles += len(plans)
                dim_latest_contributor: Optional[int] = triggered_by_account_id
                dim_latest_ts = run_started

                pool_cm = (
                    ProcessPoolExecutor(
                        max_workers=workers,
                        mp_context=mp.get_context("spawn"),
                        initializer=_init_render_worker,
                    )
                    if use_multiprocess
                    else nullcontext(None)
                )
                loop = asyncio.get_running_loop()

                with pool_cm as render_pool:
                    # 两种引擎遵守相同的提交边界。整批只写一次区块状态。
                    for batch_start in range(0, len(plans), effective_batch_size):
                        # 用读盘前的水位，防止把算图期间才落盘的变化一并标成已读。
                        batch_started = _now_utc()
                        batch = plans[batch_start:batch_start + effective_batch_size]
                        batch_created_files = []
                        batch_obsolete: set[str] = set()
                        rendered_batch: dict[
                            tuple[int, int],
                            tuple[str, str, bool, int, int, Optional[datetime]],
                        ] = {}

                        # Phase A（无 DB 事务 / 无锁）：优先 Rust rayon 并行算图落盘，其次 Python 多进程池
                        if rust_bin is not None:
                            tile_tasks = [(t.tx, t.ty, t.coords) for t in batch]

                            def _on_rust_tile_done() -> None:
                                _RENDER_PROGRESS.done_tiles += 1

                            rendered_batch = await render_z0_batch_rust(
                                rust_bin,
                                mc_world_root=settings.mc_world_root,
                                map_data_root=settings.map_data_root,
                                dimension_key=dim_key,
                                workers=workers,
                                tile_tasks=tile_tasks,
                                on_tile_done=_on_rust_tile_done,
                            )
                            for _k, (rel_path, _h, created_new, *_rest) in rendered_batch.items():
                                if created_new:
                                    batch_created_files.append(rel_path)
                        elif render_pool is not None:
                            futures = [
                                loop.run_in_executor(
                                    render_pool,
                                    _render_and_write_z0_worker,
                                    settings.mc_world_root,
                                    settings.map_data_root,
                                    settings.mc_mods_root,
                                    dim_key,
                                    tile.tx,
                                    tile.ty,
                                    tile.coords,
                                )
                                for tile in batch
                            ]
                            for done_fut in asyncio.as_completed(futures):
                                (
                                    r_tx,
                                    r_ty,
                                    rel_path,
                                    content_hash,
                                    created_new,
                                    size_bytes,
                                    mca_cnt,
                                    mca_ts,
                                ) = await done_fut
                                if created_new:
                                    batch_created_files.append(rel_path)
                                rendered_batch[(r_tx, r_ty)] = (
                                    rel_path,
                                    content_hash,
                                    created_new,
                                    size_bytes,
                                    mca_cnt,
                                    mca_ts,
                                )
                                _RENDER_PROGRESS.done_tiles += 1
                        else:
                            for tile in batch:
                                tx, ty, coords = tile.tx, tile.ty, tile.coords
                                async with _RENDER_SEMAPHORE:
                                    png_bytes, mca_cnt, mca_ts = await asyncio.to_thread(
                                        render_z0_tile_png,
                                        settings.mc_world_root,
                                        dim_key,
                                        tx,
                                        ty,
                                        coords,
                                        map_data_root=settings.map_data_root,
                                        mc_mods_root=settings.mc_mods_root,
                                    )
                                rel_path, content_hash, created_new = await asyncio.to_thread(
                                    write_tile_cas,
                                    settings.map_data_root,
                                    dim_key,
                                    0,
                                    tx,
                                    ty,
                                    png_bytes,
                                )
                                if created_new:
                                    batch_created_files.append(rel_path)
                                rendered_batch[(tx, ty)] = (
                                    rel_path,
                                    content_hash,
                                    created_new,
                                    len(png_bytes),
                                    mca_cnt,
                                    mca_ts,
                                )
                                _RENDER_PROGRESS.done_tiles += 1

                        # 精确匹配每个区块的快照版本，避免吞掉算图期间到达的新上报。
                        ids = [cid for tile in batch for cid in tile.chunk_ids]
                        revisions = [rev for tile in batch for rev in tile.revisions]
                        dim_obj = await worldmap_repo.get_dimension_by_key(session, dim_key)
                        if dim_obj is None:
                            break
                        rev = await worldmap_repo.bump_dimension_revision(session, dim_id)
                        updated_z0: set[tuple[int, int]] = set()
                        latest_dim_contributor: Optional[int] = triggered_by_account_id
                        latest_dim_ts = run_started

                        for tile in batch:
                            tx, ty = tile.tx, tile.ty
                            tile_contributor = tile.contributor or triggered_by_account_id
                            tile_source_ts = from_epoch_us(tile.source_us)

                            (
                                rel_path,
                                content_hash,
                                _created_new,
                                size_bytes,
                                mca_cnt,
                                mca_ts,
                            ) = rendered_batch[(tx, ty)]
                            if mca_ts is not None and mca_ts > tile_source_ts:
                                tile_source_ts = mca_ts

                            note = (
                                f"服务器 .mca 渲染 {mca_cnt}/{len(tile.coords)} 区块"
                                if mca_cnt > 0
                                else f"点亮区块占位渲染 {len(tile.coords)} 区块"
                            )
                            z0_tile, ver_created = await worldmap_repo.upsert_tile_and_version(
                                session,
                                dimension_id=dim_id,
                                z=0,
                                tx=tx,
                                ty=ty,
                                file_path=rel_path,
                                content_hash=content_hash,
                                lit_chunk_count=len(tile.coords),
                                contributor_account_id=tile_contributor,
                                trigger_reason=trigger_reason,
                                source_timestamp=tile_source_ts,
                                revision=rev,
                                note=note,
                                file_size_bytes=size_bytes,
                            )
                            if ver_created:
                                await _maybe_compact_previous_version(
                                    session,
                                    settings.map_data_root,
                                    dim_key,
                                    z0_tile,
                                    None,
                                    enable_pixel_delta=map_settings.enable_pixel_delta,
                                    created_files=batch_created_files,
                                    obsolete_candidates=batch_obsolete,
                                )

                            total_chunks_processed += len(tile.coords)
                            total_tiles_updated += 1
                            if ver_created:
                                total_versions_created += 1
                            _RENDER_PROGRESS.chunks_processed = total_chunks_processed
                            _RENDER_PROGRESS.tiles_updated = total_tiles_updated
                            _RENDER_PROGRESS.new_versions_created = total_versions_created
                            updated_z0.add((tx, ty))
                            if tile_contributor is not None:
                                latest_dim_contributor = tile_contributor
                            if tile_source_ts > latest_dim_ts:
                                latest_dim_ts = tile_source_ts

                        await worldmap_repo.mark_batch_chunks_rendered(
                            session, dim_id, ids, revisions, batch_started
                        )
                        if updated_z0:
                            p_tiles, p_vers = await _rebuild_pyramid_ancestors(
                                session,
                                settings.map_data_root,
                                dim_obj,
                                updated_z0,
                                contributor_account_id=latest_dim_contributor,
                                trigger_reason=trigger_reason,
                                source_timestamp=latest_dim_ts,
                                revision=rev,
                                created_files=batch_created_files,
                                obsolete_candidates=batch_obsolete,
                                enable_pixel_delta=map_settings.enable_pixel_delta,
                                note="父级金字塔自动更新",
                                start_child_z=0,
                                stop_parent_z=-1,
                                render_pool=render_pool,
                                rust_bin=rust_bin,
                                rust_workers=workers,
                            )
                            total_tiles_updated += p_tiles
                            total_versions_created += p_vers
                            dim_updated_z1.update((tx >> 1, ty >> 1) for tx, ty in updated_z0)
                            if latest_dim_contributor is not None:
                                dim_latest_contributor = latest_dim_contributor
                            if latest_dim_ts > dim_latest_ts:
                                dim_latest_ts = latest_dim_ts

                        current_run = await session.get(MapRenderRun, run_row_id)
                        if current_run is not None:
                            current_run.chunks_processed = total_chunks_processed
                            current_run.tiles_updated = total_tiles_updated
                            current_run.new_versions_created = total_versions_created

                        await session.commit()
                        batch_created_files = []
                        if batch_obsolete:
                            await _cleanup_unreferenced_candidates(
                                session, settings.map_data_root, batch_obsolete, grace_seconds=0
                            )

                    # 5. 整维度全部批次落盘后，统一重建一次高层金字塔 z-2 .. z-4，避免反复重写顶层版本
                    if dim_updated_z1:
                        _RENDER_PROGRESS.phase = "pyramid"
                        batch_created_files = []
                        batch_obsolete = set()
                        dim_obj = await worldmap_repo.get_dimension_by_key(session, dim_key)
                        if dim_obj is not None:
                            top_rev = await worldmap_repo.bump_dimension_revision(session, dim_id)
                            p_tiles, p_vers = await _rebuild_pyramid_ancestors(
                                session,
                                settings.map_data_root,
                                dim_obj,
                                dim_updated_z1,
                                contributor_account_id=dim_latest_contributor,
                                trigger_reason=trigger_reason,
                                source_timestamp=dim_latest_ts,
                                revision=top_rev,
                                created_files=batch_created_files,
                                obsolete_candidates=batch_obsolete,
                                enable_pixel_delta=map_settings.enable_pixel_delta,
                                note="高层金字塔汇总更新",
                                start_child_z=-1,
                                stop_parent_z=PYRAMID_MIN_Z,
                                render_pool=render_pool,
                                rust_bin=rust_bin,
                                rust_workers=workers,
                            )
                            total_tiles_updated += p_tiles
                            total_versions_created += p_vers
                            await session.commit()
                            batch_created_files = []
                            if batch_obsolete:
                                await _cleanup_unreferenced_candidates(
                                    session, settings.map_data_root, batch_obsolete, grace_seconds=0
                                )

            final_run = await session.get(MapRenderRun, run_row_id)
            finished_at = _now_utc()
            if final_run is not None:
                final_run.status = "completed"
                final_run.chunks_processed = total_chunks_processed
                final_run.tiles_updated = total_tiles_updated
                final_run.new_versions_created = total_versions_created
                final_run.finished_at = finished_at
            await session.commit()
            _RENDER_PROGRESS.running = False
            _RENDER_PROGRESS.phase = "completed"
            _RENDER_PROGRESS.chunks_processed = total_chunks_processed
            _RENDER_PROGRESS.tiles_updated = total_tiles_updated
            _RENDER_PROGRESS.new_versions_created = total_versions_created
            _RENDER_PROGRESS.finished_at = finished_at

        except Exception as exc:
            await session.rollback()
            await _cleanup_failed_batch(session, settings.map_data_root, batch_created_files)
            logger.exception("worldmap render cycle failed: %s", exc)
            failed_at = _now_utc()
            _RENDER_PROGRESS.running = False
            _RENDER_PROGRESS.phase = "failed"
            _RENDER_PROGRESS.error_message = str(exc)[:500]
            _RENDER_PROGRESS.finished_at = failed_at
            # 若前序批次已提交过 run_row，原地更新为 failed 并保留累计进度，避免残留僵尸 running 行
            existing_run = await session.get(MapRenderRun, run_row_id)
            if existing_run is not None:
                # 当前批回滚后，以数据库中最后一次成功提交的进度为准。
                _RENDER_PROGRESS.chunks_processed = existing_run.chunks_processed
                _RENDER_PROGRESS.tiles_updated = existing_run.tiles_updated
                _RENDER_PROGRESS.new_versions_created = existing_run.new_versions_created
                existing_run.status = "failed"
                existing_run.error_message = str(exc)[:500]
                existing_run.finished_at = _now_utc()
            else:
                fail_row = MapRenderRun(
                    trigger_reason=trigger_reason,
                    status="failed",
                    triggered_by_account_id=triggered_by_account_id,
                    error_message=str(exc)[:500],
                    started_at=run_started,
                    finished_at=_now_utc(),
                )
                session.add(fail_row)
            await session.commit()
            raise

        runs = await worldmap_repo.list_recent_render_runs(session, limit=1)
        return runs[0]


async def rollback_tile(
    session: AsyncSession,
    *,
    dimension_key: str,
    z: int,
    tx: int,
    ty: int,
    target_version_no: int,
    operator_account_id: int,
    note: Optional[str] = None,
) -> TileRollbackResponse:
    """将指定瓦片回滚至历史版本（append-only 追加新版本号指向历史不可变磁盘文件）。"""
    settings = get_settings()
    if not settings.map_data_root or not settings.map_data_root.strip():
        raise MapDataNotConfigured("map_data_root is not configured")

    dim = await worldmap_repo.get_dimension_by_key(session, dimension_key)
    if dim is None:
        raise worldmap_repo.WorldMapNotFound("dimension not found")

    target_ver = (
        await session.execute(
            select(MapTileVersion).where(
                MapTileVersion.dimension_id == dim.id,
                MapTileVersion.z == z,
                MapTileVersion.tx == tx,
                MapTileVersion.ty == ty,
                MapTileVersion.version_no == target_version_no,
            )
        )
    ).scalar_one_or_none()
    if target_ver is None:
        raise worldmap_repo.WorldMapNotFound(
            f"tile version v{target_version_no} not found"
        )

    # 读取目标历史版本全图（若为 reverse_delta 则沿逆向链无损还原）
    loaded = await load_tile_png(
        session,
        settings.map_data_root,
        dim.dimension_key,
        z,
        tx,
        ty,
        version_no=target_version_no,
    )
    if loaded is None:
        raise worldmap_repo.WorldMapNotFound("historical tile file missing on disk")
    restored_png, restored_hash, _, _, target_storage_kind = loaded

    created_files: list[str] = []
    obsolete_candidates: set[str] = set()
    try:
        map_settings = await worldmap_repo.get_settings_snapshot(session)
        if target_storage_kind == "full":
            new_file_path = target_ver.file_path
            new_hash = target_ver.content_hash
        else:
            # 目标版本已被压成 reverse_delta：把还原后的全图原子落盘作为新 HEAD
            new_file_path, new_hash, created_new = await asyncio.to_thread(
                write_tile_cas,
                settings.map_data_root,
                dim.dimension_key,
                z,
                tx,
                ty,
                restored_png,
            )
            if created_new:
                created_files.append(new_file_path)

        rev = await worldmap_repo.bump_dimension_revision(session, dim.id)
        rollback_note = (
            f"回滚至 v{target_version_no}" + (f"（{note.strip()}）" if note and note.strip() else "")
        )
        tile, ver_created = await worldmap_repo.upsert_tile_and_version(
            session,
            dimension_id=dim.id,
            z=z,
            tx=tx,
            ty=ty,
            file_path=new_file_path,
            content_hash=new_hash,
            lit_chunk_count=target_ver.lit_chunk_count,
            contributor_account_id=operator_account_id,
            trigger_reason="rollback",
            source_timestamp=target_ver.source_timestamp,
            revision=rev,
            note=rollback_note,
            file_size_bytes=len(restored_png),
        )
        if ver_created:
            await _maybe_compact_previous_version(
                session,
                settings.map_data_root,
                dim.dimension_key,
                tile,
                restored_png,
                enable_pixel_delta=map_settings.enable_pixel_delta,
                created_files=created_files,
                obsolete_candidates=obsolete_candidates,
            )
        if z == 0:
            await _rebuild_pyramid_ancestors(
                session,
                settings.map_data_root,
                dim,
                {(tx, ty)},
                contributor_account_id=operator_account_id,
                trigger_reason="rollback",
                source_timestamp=target_ver.source_timestamp,
                revision=rev,
                created_files=created_files,
                obsolete_candidates=obsolete_candidates,
                enable_pixel_delta=map_settings.enable_pixel_delta,
                note=f"随 z0 ({tx},{ty}) 回滚同步刷新",
            )
        await session.commit()
        created_files.clear()
        if obsolete_candidates:
            await _cleanup_unreferenced_candidates(
                session, settings.map_data_root, obsolete_candidates, grace_seconds=0
            )
    except Exception:
        await session.rollback()
        await _cleanup_failed_batch(session, settings.map_data_root, created_files)
        raise

    return TileRollbackResponse(
        dimension_key=dim.dimension_key,
        z=z,
        tx=tx,
        ty=ty,
        new_version_no=tile.version_no,
        rolled_back_to_version_no=target_version_no,
        file_path=tile.file_path,
        content_hash=tile.content_hash,
    )


async def run_version_gc(
    session: AsyncSession,
    *,
    grace_seconds: int = 300,
    tmp_max_age_seconds: int = 3600,
) -> WorldMapGcResponse:
    """二阶段引用计数安全清理过期版本与孤儿瓦片文件。

    Phase 1：在 DB 事务内按保留条数与保留天数裁剪最旧版本（绝不删当前 HEAD），提交；
    Phase 2：重新核对 ``tiles`` + ``tile_versions`` 剩余引用，仅删除彻底零引用且超过宽限期的磁盘文件，
             同时顺手清理 ``.tmp/`` 残留临时文件。
    """
    settings = get_settings()
    if not settings.map_data_root or not settings.map_data_root.strip():
        raise MapDataNotConfigured("map_data_root is not configured")

    async with _CYCLE_LOCK:
        map_settings = await worldmap_repo.get_settings_snapshot(session)
        versions_pruned, candidates = await worldmap_repo.prune_expired_tile_versions(
            session,
            retention_count=map_settings.version_retention_count,
            retention_days=map_settings.version_retention_days,
        )
        await session.commit()

        files_deleted, bytes_freed = await _cleanup_unreferenced_candidates(
            session,
            settings.map_data_root,
            candidates,
            grace_seconds=grace_seconds,
        )
        tmp_cleaned = await asyncio.to_thread(
            cleanup_stale_tmp_files,
            settings.map_data_root,
            max_age_seconds=tmp_max_age_seconds,
        )
        return WorldMapGcResponse(
            versions_pruned=versions_pruned,
            files_deleted=files_deleted,
            bytes_freed=bytes_freed,
            tmp_files_cleaned=tmp_cleaned,
        )


# ===========================================================================
# 固定周期后台渲染调度器（挂载于 FastAPI lifespan）
# ===========================================================================


def release_idle_render_memory() -> dict[str, int]:
    """服务器无人休眠时释放常驻渲染缓存并触发一次 GC。"""
    webp_cleared = clear_webp_cache()
    mod_colors_cleared = mod_color_resolver.clear_memory_cache()
    gc_collected = gc.collect()
    return {
        "webp_cleared": webp_cleared,
        "mod_colors_cleared": mod_colors_cleared,
        "gc_collected": gc_collected,
    }


class WorldMapScheduler:
    """固定间隔后台调度器：按 ``worldmap.refresh_interval_seconds`` 周期执行覆盖渲染，并按小时定时 GC。

    当已接入 MCDR 在线人数上报且服务器内无人（或服务端已停止 / 心跳超时）时，
    自动停止渲染倒计时并释放渲染内存缓存，协程纯事件挂起直至玩家再次上线。
    """

    def __init__(self, *, presence_ttl_seconds: int = 180) -> None:
        self._task: Optional[asyncio.Task[None]] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._wake_event: Optional[asyncio.Event] = None
        self._next_scheduled_at: Optional[datetime] = None
        self._last_gc_at: Optional[datetime] = None
        self._presence_ttl_seconds = max(30, presence_ttl_seconds)
        self._online_players: Optional[int] = None
        self._server_running: bool = True
        self._presence_updated_at: Optional[datetime] = None
        self._last_explicit_zero_at: Optional[datetime] = None
        self._idle_paused: bool = False
        self._memory_released_for_idle: bool = False

    @property
    def next_scheduled_at(self) -> Optional[datetime]:
        return self._next_scheduled_at

    @property
    def online_players(self) -> Optional[int]:
        """当前已知在线玩家数；未接入 MCDR 上报时返回 ``None``，心跳超时后视为 ``0``。"""
        if self._online_players is None:
            return None
        if not self._server_running:
            return 0
        if self._online_players > 0 and self._presence_updated_at is not None:
            age = (_now_utc() - self._presence_updated_at).total_seconds()
            if age > self._presence_ttl_seconds:
                return 0
        return self._online_players

    @property
    def is_idle_paused(self) -> bool:
        return self._idle_paused or self._should_pause_for_no_players()

    def _should_pause_for_no_players(self) -> bool:
        count = self.online_players
        return count is not None and count <= 0

    def scheduler_state(
        self, auto_render_enabled: bool
    ) -> Literal["running", "paused_no_players", "disabled"]:
        if not auto_render_enabled:
            return "disabled"
        if self._should_pause_for_no_players():
            return "paused_no_players"
        return "running"

    def _wake_loop(self) -> None:
        if self._wake_event is not None:
            self._wake_event.set()

    def update_server_presence(
        self, online_players: int, *, server_running: bool = True
    ) -> bool:
        """更新 MCDR 上报的服务器在线人数与运行状态。

        返回 ``True`` 表示状态发生变更（进入休眠或从休眠唤醒）。
        """
        was_paused = self._should_pause_for_no_players()
        now = _now_utc()
        normalized_count = max(0, int(online_players)) if server_running else 0
        self._online_players = normalized_count
        self._server_running = bool(server_running)
        self._presence_updated_at = now
        if normalized_count == 0:
            self._last_explicit_zero_at = now
            self._next_scheduled_at = None
        else:
            self._last_explicit_zero_at = None

        now_paused = self._should_pause_for_no_players()
        if now_paused and not was_paused:
            self._idle_paused = True
            self._release_idle_memory_once()
            self._wake_loop()
            return True
        if not now_paused and was_paused:
            self._idle_paused = False
            self._memory_released_for_idle = False
            self._wake_loop()
            return True
        if now_paused and not self._memory_released_for_idle:
            self._idle_paused = True
            self._release_idle_memory_once()
            self._wake_loop()
        return False

    def note_player_activity(self) -> None:
        """客户端模组上报区块探索时刷新活跃状态（防止 MCDR 心跳偶发丢包导致误暂停）。"""
        now = _now_utc()
        if self._online_players is None:
            return
        if self._last_explicit_zero_at is not None:
            if (now - self._last_explicit_zero_at).total_seconds() < 10:
                return
        if self._online_players <= 0 or not self._server_running:
            self._online_players = 1
            self._server_running = True
            self._idle_paused = False
            self._memory_released_for_idle = False
            self._presence_updated_at = now
            self._wake_loop()
        else:
            self._presence_updated_at = now

    def notify_settings_changed(self) -> None:
        """管理员更新定时开关或刷新间隔后唤醒调度循环立即生效。"""
        self._wake_loop()

    def _release_idle_memory_once(self) -> None:
        if self._memory_released_for_idle:
            return
        self._memory_released_for_idle = True
        stats = release_idle_render_memory()
        logger.info(
            "worldmap scheduler paused (no online players); released webp=%d mod_colors=%d gc=%d",
            stats["webp_cleared"],
            stats["mod_colors_cleared"],
            stats["gc_collected"],
        )

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event = asyncio.Event()
        self._wake_event = asyncio.Event()
        self._task = asyncio.create_task(self._loop(), name="worldmap-scheduler")

    async def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        if self._wake_event is not None:
            self._wake_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        self._next_scheduled_at = None

    async def _wait_stop_or_wake(self, timeout: Optional[float] = None) -> Literal["stop", "wake", "timeout"]:
        assert self._stop_event is not None and self._wake_event is not None
        stop_task = asyncio.create_task(self._stop_event.wait())
        wake_task = asyncio.create_task(self._wake_event.wait())
        try:
            done, pending = await asyncio.wait(
                {stop_task, wake_task},
                timeout=timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            for task in pending:
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            if self._stop_event.is_set():
                return "stop"
            if wake_task in done:
                self._wake_event.clear()
                return "wake"
            return "timeout"
        except asyncio.CancelledError:
            stop_task.cancel()
            wake_task.cancel()
            raise

    async def _loop(self) -> None:
        assert self._stop_event is not None and self._wake_event is not None
        while not self._stop_event.is_set():
            if self._should_pause_for_no_players():
                self._idle_paused = True
                self._next_scheduled_at = None
                self._release_idle_memory_once()
                outcome = await self._wait_stop_or_wake(timeout=None)
                if outcome == "stop":
                    break
                continue

            self._idle_paused = False
            self._memory_released_for_idle = False

            interval = get_settings().worldmap_refresh_interval_seconds
            auto_enabled = get_settings().worldmap_auto_render_enabled
            try:
                async with async_session_factory() as session:
                    snap = await worldmap_repo.get_settings_snapshot(session)
                    interval = max(10, snap.refresh_interval_seconds)
                    auto_enabled = snap.auto_render_enabled
            except Exception:
                # 启动阶段 DB 未迁移/暂不可达时回退默认间隔，不中断循环
                pass

            self._next_scheduled_at = (
                _now_utc() + timedelta(seconds=interval) if auto_enabled else None
            )
            outcome = await self._wait_stop_or_wake(timeout=interval)
            if outcome == "stop":
                break
            if outcome == "wake":
                # 人数变更（含变 0）或设置变更，立刻重评估状态而不误触发渲染
                continue

            if self._should_pause_for_no_players():
                continue

            settings = get_settings()
            if not settings.map_data_root or not settings.map_data_root.strip():
                continue

            try:
                async with async_session_factory() as session:
                    snap = await worldmap_repo.get_settings_snapshot(session)
                    await session.commit()
                    if snap.auto_render_enabled and not self._should_pause_for_no_players():
                        await run_render_cycle(session, trigger_reason="scheduled")
                    gc_due = self._last_gc_at is None or (
                        _now_utc() - self._last_gc_at
                        >= timedelta(hours=max(1, snap.gc_interval_hours))
                    )
                    if gc_due:
                        try:
                            gc_res = await run_version_gc(session, grace_seconds=300)
                            self._last_gc_at = _now_utc()
                            if gc_res.versions_pruned > 0 or gc_res.files_deleted > 0:
                                logger.info(
                                    "worldmap auto-gc pruned=%d deleted=%d freed=%dB",
                                    gc_res.versions_pruned,
                                    gc_res.files_deleted,
                                    gc_res.bytes_freed,
                                )
                        except Exception as gc_exc:
                            logger.warning("scheduled worldmap gc failed: %s", gc_exc)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("scheduled worldmap render tick failed: %s", exc)


scheduler = WorldMapScheduler()
