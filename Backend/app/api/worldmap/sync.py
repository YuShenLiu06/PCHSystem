"""客户端模组同步端点（按 MC 原生区块坐标上报点亮 + 拉取增量清单）。

硬边界：
- 仅同步已点亮区块与共享地标；**不含任何生物/实体/玩家雷达字段**。
- 仅接受 Bearer JWT（``get_map_sync_account``，锚 ``WebAccount``，守 H-2 与 M1）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_map_sync_account
from app.core.db import get_session
from app.models.user import WebAccount
from app.repositories import worldmap_repo
from app.services.worldmap.service import scheduler
from app.schemas.worldmap import (
    ChunkSyncRequest,
    ChunkSyncResponse,
    SyncManifestResponse,
    SyncServer,
    SyncServerDirectory,
    SyncServerEndpoint,
    normalize_dimension_key,
)

router = APIRouter()


@router.get(
    "/sync/servers",
    response_model=SyncServerDirectory,
    summary="获取允许同步的游戏入口（客户端本地匹配）",
)
async def get_sync_servers(
    response: Response,
    _account: WebAccount = Depends(get_map_sync_account),
    session: AsyncSession = Depends(get_session),
) -> SyncServerDirectory:
    response.headers["Cache-Control"] = "private, no-store"
    directory = await worldmap_repo.get_server_directory(session)
    servers = []
    for server in directory.servers:
        if not server.enabled:
            continue
        endpoints = [
            SyncServerEndpoint(host=entry.host, port=entry.port)
            for entry in server.endpoints if not entry.shared_proxy
        ]
        if endpoints:
            servers.append(SyncServer(map_id=server.map_id, kind=server.kind, endpoints=endpoints))
    return SyncServerDirectory(revision=directory.revision, ttl_seconds=300, servers=servers)


@router.post(
    "/sync/chunks",
    response_model=ChunkSyncResponse,
    summary="上报已探索点亮的区块（按最新时间戳覆盖归属并排队等待固定周期渲染）",
)
async def post_sync_chunks(
    body: ChunkSyncRequest,
    account: WebAccount = Depends(get_map_sync_account),
    session: AsyncSession = Depends(get_session),
) -> ChunkSyncResponse:
    settings = await worldmap_repo.get_settings_snapshot(session)
    if not settings.sync_enabled:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "worldmap sync is disabled")
    if len(body.chunks) > settings.max_chunks_per_sync:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"too many chunks in one request (max {settings.max_chunks_per_sync})",
        )

    newly_lit, updated_latest, ignored_older, head_rev = (
        await worldmap_repo.report_lit_chunks(
            session, body.dimension_key, account.id, body.chunks
        )
    )
    await session.commit()
    scheduler.note_player_activity()
    return ChunkSyncResponse(
        dimension_key=body.dimension_key,
        newly_lit=newly_lit,
        updated_latest=updated_latest,
        ignored_older=ignored_older,
        head_revision=head_rev,
    )


@router.get(
    "/sync/manifest",
    response_model=SyncManifestResponse,
    summary="拉取增量清单（since_rev 后变更的 z0 瓦片索引 + 地标增量与墓碑）",
)
async def get_sync_manifest(
    dimension_key: str = Query(default="minecraft:overworld"),
    since_rev: int = Query(default=0, ge=0),
    waypoint_snapshot: bool = Query(default=False),
    include_waypoints: bool = Query(default=True, description="是否查询标点，关闭时忽略标点快照请求"),
    include_tiles: bool = Query(default=True, description="是否查询瓦片索引"),
    account: WebAccount = Depends(get_map_sync_account),
    session: AsyncSession = Depends(get_session),
) -> SyncManifestResponse:
    try:
        norm_dim = normalize_dimension_key(dimension_key)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc

    if include_tiles:
        head_rev, tiles = await worldmap_repo.list_tiles(
            session, norm_dim, z=0, since_rev=since_rev
        )
    else:
        dimension = await worldmap_repo.get_dimension_by_key(session, norm_dim)
        head_rev = dimension.head_revision if dimension else 0
        tiles = []
    waypoints = []
    if include_waypoints:
        waypoints = await worldmap_repo.list_waypoints(
            session,
            viewer_account_id=account.id,
            viewer_role=account.role,
            dimension_key=norm_dim,
            visibility="all",
            since_rev=0 if waypoint_snapshot else since_rev,
            include_deleted=not waypoint_snapshot,
        )
    settings = await worldmap_repo.get_settings_snapshot(session)
    return SyncManifestResponse(
        dimension_key=norm_dim,
        head_revision=head_rev,
        changed_tiles=tiles,
        changed_waypoints=waypoints,
        waypoint_snapshot=include_waypoints and waypoint_snapshot,
        waypoint_writes_enabled=settings.sync_enabled,
    )
