"""世界概览、瓦片索引与读取、区块贡献者查询、版本历史与回滚端点。"""
from __future__ import annotations

import asyncio
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ViewerIdentity, get_current_viewer, require_role
from app.core.config import get_settings
from app.core.db import get_session
from app.models.user import WebAccount
from app.repositories import worldmap_repo
from app.schemas.worldmap import (
    ChunkMetaResponse,
    TileListResponse,
    TileRollbackRequest,
    TileRollbackResponse,
    TileVersionListResponse,
    WorldsOverviewResponse,
    normalize_dimension_key,
)
from app.services.worldmap.anvil_renderer import (
    PYRAMID_MIN_Z,
    convert_png_to_lossless_webp,
)
from app.services.worldmap.service import load_tile_png, rollback_tile, scheduler
from app.services.worldmap.storage import MapDataNotConfigured

router = APIRouter()

_MAX_VIEWPORT_CHUNKS = 16_384


def _parse_dim_or_422(raw: str) -> str:
    try:
        return normalize_dimension_key(raw)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc


@router.get("/worlds", response_model=WorldsOverviewResponse, summary="全服地图维度概览与刷新状态")
async def get_worlds_overview(
    _viewer: ViewerIdentity = Depends(get_current_viewer),
    session: AsyncSession = Depends(get_session),
) -> WorldsOverviewResponse:
    settings = get_settings()
    dims = await worldmap_repo.list_dimension_summaries(session)
    map_settings = await worldmap_repo.get_settings_snapshot(session)
    runs = await worldmap_repo.list_recent_render_runs(session, limit=1)
    await session.commit()
    return WorldsOverviewResponse(
        dimensions=dims,
        world_source_configured=bool(settings.mc_world_root.strip()),
        map_data_configured=bool(settings.map_data_root.strip()),
        settings=map_settings,
        last_render_run=runs[0] if runs else None,
        next_scheduled_at=scheduler.next_scheduled_at,
    )


@router.get("/worlds/{dim_key}/tiles", response_model=TileListResponse, summary="列出指定缩放层的有效瓦片索引")
async def get_world_tiles(
    dim_key: str,
    z: int = Query(default=0, ge=PYRAMID_MIN_Z, le=0),
    since_rev: int = Query(default=0, ge=0),
    _viewer: ViewerIdentity = Depends(get_current_viewer),
    session: AsyncSession = Depends(get_session),
) -> TileListResponse:
    norm_dim = _parse_dim_or_422(dim_key)
    head_rev, tiles = await worldmap_repo.list_tiles(
        session, norm_dim, z, since_rev=since_rev
    )
    return TileListResponse(
        dimension_key=norm_dim, z=z, head_revision=head_rev, tiles=tiles
    )


@router.get(
    "/worlds/{dim_key}/tiles/{z}/{tx}/{ty}.png",
    summary="按 DB 磁盘索引读取瓦片（支持历史 Diff 还原、ETag 304 与无损 WebP 协商）",
)
async def get_tile_png(
    dim_key: str,
    z: int,
    tx: int,
    ty: int,
    request: Request,
    version: Optional[int] = Query(default=None, ge=1),
    format: Optional[Literal["png", "webp"]] = Query(default=None),
    _viewer: ViewerIdentity = Depends(get_current_viewer),
    session: AsyncSession = Depends(get_session),
) -> Response:
    if z < PYRAMID_MIN_Z or z > 0:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "zoom z out of range")
    norm_dim = _parse_dim_or_422(dim_key)

    accept_header = request.headers.get("accept", "").lower()
    want_webp = format == "webp" or (format is None and "image/webp" in accept_header)

    settings = get_settings()
    try:
        loaded = await load_tile_png(
            session,
            settings.map_data_root,
            norm_dim,
            z,
            tx,
            ty,
            version_no=version,
        )
    except MapDataNotConfigured as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc

    if loaded is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "tile not found")
    png_bytes, content_hash, version_no, file_path, storage_kind = loaded

    etag = f'"{content_hash}-webp"' if want_webp else f'"{content_hash}"'
    cache_control = "private, max-age=86400" if version is not None else "private, max-age=60"
    base_headers = {
        "ETag": etag,
        "Vary": "Accept, Accept-Encoding",
        "X-Tile-Version": str(version_no),
        "X-Tile-Path": file_path,
        "X-Tile-Storage": storage_kind,
        "Cache-Control": cache_control,
    }

    if_none_match = request.headers.get("if-none-match")
    if if_none_match and if_none_match.strip() == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=base_headers)

    if want_webp:
        payload = await asyncio.to_thread(
            convert_png_to_lossless_webp, content_hash, png_bytes
        )
        return Response(content=payload, media_type="image/webp", headers=base_headers)

    return Response(content=png_bytes, media_type="image/png", headers=base_headers)


@router.get(
    "/worlds/{dim_key}/chunks/meta",
    response_model=ChunkMetaResponse,
    summary="查询视口内已点亮区块的贡献者归属（鼠标悬停提示）",
)
async def get_chunks_meta(
    dim_key: str,
    min_cx: int = Query(...),
    max_cx: int = Query(...),
    min_cz: int = Query(...),
    max_cz: int = Query(...),
    _viewer: ViewerIdentity = Depends(get_current_viewer),
    session: AsyncSession = Depends(get_session),
) -> ChunkMetaResponse:
    norm_dim = _parse_dim_or_422(dim_key)
    if max_cx < min_cx or max_cz < min_cz:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "invalid chunk bounding box"
        )
    area = (max_cx - min_cx + 1) * (max_cz - min_cz + 1)
    if area > _MAX_VIEWPORT_CHUNKS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"viewport chunk area too large ({area} > {_MAX_VIEWPORT_CHUNKS})",
        )
    chunks = await worldmap_repo.list_chunks_attribution(
        session, norm_dim, min_cx, max_cx, min_cz, max_cz
    )
    return ChunkMetaResponse(dimension_key=norm_dim, chunks=chunks)


@router.get(
    "/worlds/{dim_key}/versions",
    response_model=TileVersionListResponse,
    summary="查询瓦片版本历史",
)
async def get_tile_versions(
    dim_key: str,
    z: Optional[int] = Query(default=0, ge=PYRAMID_MIN_Z, le=0),
    tx: Optional[int] = Query(default=None),
    ty: Optional[int] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _viewer: ViewerIdentity = Depends(get_current_viewer),
    session: AsyncSession = Depends(get_session),
) -> TileVersionListResponse:
    norm_dim = _parse_dim_or_422(dim_key)
    versions = await worldmap_repo.list_tile_versions(
        session, norm_dim, z=z, tx=tx, ty=ty, limit=limit
    )
    return TileVersionListResponse(dimension_key=norm_dim, versions=versions)


@router.post(
    "/worlds/{dim_key}/tiles/{z}/{tx}/{ty}/rollback",
    response_model=TileRollbackResponse,
    summary="回滚指定瓦片至历史版本（仅管理员）",
)
async def post_tile_rollback(
    dim_key: str,
    z: int,
    tx: int,
    ty: int,
    body: TileRollbackRequest,
    account: WebAccount = Depends(require_role("admin")),
    session: AsyncSession = Depends(get_session),
) -> TileRollbackResponse:
    if z < PYRAMID_MIN_Z or z > 0:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "zoom z out of range")
    norm_dim = _parse_dim_or_422(dim_key)
    try:
        return await rollback_tile(
            session,
            dimension_key=norm_dim,
            z=z,
            tx=tx,
            ty=ty,
            target_version_no=body.target_version_no,
            operator_account_id=account.id,
            note=body.note,
        )
    except MapDataNotConfigured as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except worldmap_repo.WorldMapNotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
