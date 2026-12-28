"""全服地图定时刷新配置与手动触发渲染端点。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, Security, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    ViewerIdentity,
    bearer_scheme,
    get_current_viewer,
    require_role,
    require_service_token,
)
from app.core.config import get_settings
from app.core.db import get_session
from app.models.user import WebAccount
from app.repositories import worldmap_repo
from app.schemas.worldmap import (
    RenderNowRequest,
    RenderProgressResponse,
    RenderRunBrief,
    RenderSettingsResponse,
    ServerPresenceRequest,
    ServerPresenceResponse,
    WorldMapGcResponse,
    WorldMapSettings,
    WorldMapSettingsUpdate,
)
from app.services.worldmap.service import (
    RenderBusy,
    get_render_progress,
    run_render_cycle,
    run_version_gc,
    scheduler,
    start_background_render,
)
from app.services.worldmap.storage import MapDataNotConfigured

router = APIRouter()


@router.get("/settings", response_model=RenderSettingsResponse, summary="查看地图设置与最近渲染记录（完整游戏入口仅管理员可见）")
async def get_map_settings(
    response: Response,
    viewer: ViewerIdentity = Depends(get_current_viewer),
    authorization: str | None = Security(bearer_scheme),
    session: AsyncSession = Depends(get_session),
) -> RenderSettingsResponse:
    s = get_settings()
    include_directory = (
        authorization is not None and viewer.account is not None
        and viewer.account.role in ("admin", "owner")
    )
    if include_directory:
        response.headers["Cache-Control"] = "private, no-store"
    snap = await worldmap_repo.get_settings_snapshot(
        session, include_server_directory=include_directory
    )
    runs = await worldmap_repo.list_recent_render_runs(session, limit=10)
    stats = await worldmap_repo.get_storage_stats(session)
    return RenderSettingsResponse(
        settings=snap,
        recent_runs=runs,
        next_scheduled_at=scheduler.next_scheduled_at,
        scheduler_state=scheduler.scheduler_state(snap.auto_render_enabled),
        online_players=scheduler.online_players,
        world_source_configured=bool(s.mc_world_root.strip()),
        map_data_configured=bool(s.map_data_root.strip()),
        storage_stats=stats,
    )


@router.patch("/settings", response_model=WorldMapSettings, summary="调整地图设置与游戏入口（仅管理员）")
async def patch_map_settings(
    body: WorldMapSettingsUpdate,
    _admin: WebAccount = Depends(require_role("admin")),
    session: AsyncSession = Depends(get_session),
) -> WorldMapSettings:
    updated = await worldmap_repo.update_settings(session, body)
    await session.commit()
    if body.model_dump(exclude_none=True, exclude={"server_directory"}):
        scheduler.notify_settings_changed()
    return updated


@router.post(
    "/server-presence",
    response_model=ServerPresenceResponse,
    summary="MCDR 上报服务器在线玩家数与运行状态（无人时自动暂停渲染计时器并释放内存）",
)
async def post_server_presence(
    body: ServerPresenceRequest,
    _svc: None = Depends(require_service_token),
    session: AsyncSession = Depends(get_session),
) -> ServerPresenceResponse:
    scheduler.update_server_presence(
        body.online_players, server_running=body.server_running
    )
    snap = await worldmap_repo.get_settings_snapshot(session)
    effective_online = scheduler.online_players or 0
    return ServerPresenceResponse(
        online_players=effective_online,
        server_running=body.server_running,
        scheduler_state=scheduler.scheduler_state(snap.auto_render_enabled),
        next_scheduled_at=scheduler.next_scheduled_at,
    )


@router.post(
    "/admin/render-now",
    response_model=RenderRunBrief,
    summary="立即从服务器存储地图执行一次按最新时间覆盖渲染（仅管理员）",
)
async def post_render_now(
    body: RenderNowRequest = RenderNowRequest(),
    admin: WebAccount = Depends(require_role("admin")),
    session: AsyncSession = Depends(get_session),
) -> RenderRunBrief:
    try:
        if body.background:
            return start_background_render(
                triggered_by_account_id=admin.id,
                triggered_by_name=admin.display_name or admin.username,
                dimension_key=body.dimension_key,
                force=body.force,
                discover_from_world=body.discover_from_world,
            )
        admin_id = admin.id
        await session.commit()  # 等待工作进程时释放鉴权查询开启的只读事务
        return await run_render_cycle(
            session,
            trigger_reason="manual",
            triggered_by_account_id=admin_id,
            dimension_key=body.dimension_key,
            force=body.force,
            discover_from_world=body.discover_from_world,
        )
    except RenderBusy as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except MapDataNotConfigured as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc


@router.get(
    "/admin/render-progress",
    response_model=RenderProgressResponse,
    summary="查询当前服务器渲染实时进度（仅管理员）",
)
async def get_admin_render_progress(
    _admin: WebAccount = Depends(require_role("admin")),
) -> RenderProgressResponse:
    return get_render_progress()


@router.post(
    "/admin/gc-now",
    response_model=WorldMapGcResponse,
    summary="立即按保留策略清理过期瓦片版本与零引用磁盘文件（仅管理员）",
)
async def post_gc_now(
    _admin: WebAccount = Depends(require_role("admin")),
    session: AsyncSession = Depends(get_session),
) -> WorldMapGcResponse:
    try:
        return await run_version_gc(session, grace_seconds=0)
    except MapDataNotConfigured as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
