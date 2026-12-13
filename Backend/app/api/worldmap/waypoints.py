"""地图标点管理与客户端双向同步端点（严格区分 public / personal / shared）。"""
from __future__ import annotations

import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    ViewerIdentity,
    get_current_viewer,
    get_map_sync_account,
)
from app.core.db import get_session
from app.models.user import WebAccount
from app.repositories import worldmap_repo
from app.schemas.worldmap import (
    WaypointCreateRequest,
    WaypointItem,
    WaypointListResponse,
    WaypointSubscriptionRequest,
    WaypointSyncRequest,
    WaypointSyncResponse,
    WaypointUpdateRequest,
    normalize_dimension_key,
)

router = APIRouter()


@router.get("/waypoints", response_model=WaypointListResponse, summary="列出当前用户可见标点（含公共/共享与仅本人个人标点）")
async def get_waypoints(
    dimension_key: Optional[str] = Query(default=None),
    visibility: Literal["all", "public", "personal", "shared"] = Query(default="all"),
    q: Optional[str] = Query(default=None, max_length=80),
    viewer: ViewerIdentity = Depends(get_current_viewer),
    session: AsyncSession = Depends(get_session),
) -> WaypointListResponse:
    norm_dim: Optional[str] = None
    if dimension_key is not None and dimension_key.strip():
        try:
            norm_dim = normalize_dimension_key(dimension_key)
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc

    viewer_aid = viewer.account.id if viewer.account is not None else None
    viewer_role = viewer.account.role if viewer.account is not None else None
    items = await worldmap_repo.list_waypoints(
        session,
        viewer_account_id=viewer_aid,
        viewer_role=viewer_role,
        dimension_key=norm_dim,
        visibility=visibility,
        q=q,
    )
    return WaypointListResponse(waypoints=items)


@router.post(
    "/waypoints",
    response_model=WaypointItem,
    status_code=status.HTTP_201_CREATED,
    summary="新增地图标点（可指定 public / personal / shared）",
    responses={412: {"description": "标点编号已被使用"}},
)
async def post_waypoint(
    body: WaypointCreateRequest,
    account: WebAccount = Depends(get_map_sync_account),
    session: AsyncSession = Depends(get_session),
) -> WaypointItem:
    try:
        item = await worldmap_repo.create_waypoint(session, account.id, account.role, body)
    except worldmap_repo.WorldMapSurfaceUnavailable as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except worldmap_repo.WorldMapWaypointConflict as exc:
        raise HTTPException(status.HTTP_412_PRECONDITION_FAILED, str(exc)) from exc
    await session.commit()
    return item


@router.patch(
    "/waypoints/{waypoint_id}",
    response_model=WaypointItem,
    summary="更新地图标点（personal 仅本人；public/shared 本人或管理员）",
    responses={412: {"description": "标点内容版本冲突"}, 428: {"description": "缺少 If-Match 内容版本"}},
)
async def patch_waypoint(
    waypoint_id: uuid.UUID,
    body: WaypointUpdateRequest,
    if_match: str | None = Header(default=None),
    account: WebAccount = Depends(get_map_sync_account),
    session: AsyncSession = Depends(get_session),
) -> WaypointItem:
    try:
        item = await worldmap_repo.update_waypoint(
            session, waypoint_id, account.id, account.role, body, if_match
        )
    except worldmap_repo.WorldMapNotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except worldmap_repo.WorldMapForbidden as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    except worldmap_repo.WorldMapSurfaceUnavailable as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except worldmap_repo.WorldMapWaypointConflict as exc:
        raise HTTPException(status.HTTP_412_PRECONDITION_FAILED, str(exc)) from exc
    except worldmap_repo.WorldMapWaypointVersionRequired as exc:
        raise HTTPException(status.HTTP_428_PRECONDITION_REQUIRED, str(exc)) from exc
    await session.commit()
    return item


@router.delete(
    "/waypoints/{waypoint_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="软删除地图标点（生成 tombstones 供客户端增量移除）",
    responses={412: {"description": "标点内容版本冲突"}, 428: {"description": "缺少 If-Match 内容版本"}},
)
async def delete_waypoint(
    waypoint_id: uuid.UUID,
    if_match: str | None = Header(default=None),
    account: WebAccount = Depends(get_map_sync_account),
    session: AsyncSession = Depends(get_session),
) -> Response:
    try:
        await worldmap_repo.delete_waypoint(
            session, waypoint_id, account.id, account.role, if_match
        )
    except worldmap_repo.WorldMapNotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except worldmap_repo.WorldMapForbidden as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    except worldmap_repo.WorldMapWaypointConflict as exc:
        raise HTTPException(status.HTTP_412_PRECONDITION_FAILED, str(exc)) from exc
    except worldmap_repo.WorldMapWaypointVersionRequired as exc:
        raise HTTPException(status.HTTP_428_PRECONDITION_REQUIRED, str(exc)) from exc
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put(
    "/waypoints/{waypoint_id}/subscription",
    response_model=WaypointItem,
    summary="订阅或取消订阅其他玩家的共享标点",
)
async def put_waypoint_subscription(
    waypoint_id: uuid.UUID,
    body: WaypointSubscriptionRequest,
    account: WebAccount = Depends(get_map_sync_account),
    session: AsyncSession = Depends(get_session),
) -> WaypointItem:
    try:
        item = await worldmap_repo.set_waypoint_subscription(
            session, waypoint_id, account.id, account.role, body.subscribed
        )
    except worldmap_repo.WorldMapNotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except worldmap_repo.WorldMapWaypointConflict as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    await session.commit()
    return item


@router.post(
    "/waypoints/sync",
    response_model=WaypointSyncResponse,
    summary="兼容旧模组批量创建标点并拉取增量",
)
async def post_waypoints_sync(
    body: WaypointSyncRequest,
    account: WebAccount = Depends(get_map_sync_account),
    session: AsyncSession = Depends(get_session),
) -> WaypointSyncResponse:
    settings = await worldmap_repo.get_settings_snapshot(session)
    if not settings.sync_enabled:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "worldmap sync is disabled")

    head_rev, upserted, deleted, remote_changes = (
        await worldmap_repo.sync_waypoints_batch(
            session,
            body.dimension_key,
            account.id,
            account.role,
            body.since_rev,
            body.upserts,
        )
    )
    await session.commit()
    return WaypointSyncResponse(
        dimension_key=body.dimension_key,
        head_revision=head_rev,
        upserted=upserted,
        deleted=deleted,
        remote_changes=remote_changes,
    )
