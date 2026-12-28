import uuid
from datetime import date
from typing import Annotated

import jwt as pyjwt
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_active_uuid_optional, get_current_account, get_current_player
from app.core.config import get_settings
from app.core.db import get_session
from app.core.jwt import create_access_token, create_refresh_token, decode_token
from app.api.deps import require_service_token
from app.core.web_probe import probe_web
from app.models.user import Player, WebAccount
from app.repositories.auth_token_repo import exchange as exchange_token, issue
from app.repositories import home_repo, mod_auth_code_repo, web_account_repo
from app.repositories.player_repo import get_or_create, get_last_sheet
from app.schemas.auth import (
    AccountBrief,
    LastSheetResponse,
    MeResponse,
    ModAuthCodeExchangeRequest,
    ModAuthCodeIssueRequest,
    ModAuthCodeIssueResponse,
    PlayerBrief,
    RefreshRequest,
    TokenExchangeRequest,
    TokenExchangeResponse,
    TokenIssueRequest,
    TokenIssueResponse,
)
from app.schemas.home import (
    ContributionActivity,
    DailyContribution,
    MaterialContribution,
    MyContributionsResponse,
    ProjectProgress,
    ProjectProgressSheetId,
)
from app.services.auth_service import check_whitelist, mod_exchange_by_ip, rate_limiter

router = APIRouter(prefix="/auth", tags=["auth"])
top_router = APIRouter(tags=["me"])
_settings = get_settings()


def _account_brief(account: WebAccount) -> AccountBrief:
    """构造 AccountBrief（含 display_name）。

    exchange / refresh / /me 三端点共用，避免逐处手搓遗漏字段
    （display_name 曾在 /me 漏传 → 刷新后昵称回退显示「未设置」，bug 2026-07-19）。
    """
    return AccountBrief(
        id=account.id,
        is_temporary=account.is_temporary,
        username=account.username,
        display_name=account.display_name,
        role=account.role,
    )


@router.post("/token", response_model=TokenIssueResponse, summary="签发一次性登录 token（MCDR）")
async def post_token(
    body: TokenIssueRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
    _svc=Depends(require_service_token),
) -> TokenIssueResponse:
    if not rate_limiter.check_and_record(body.uuid):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "rate limited")
    player = await get_or_create(session, body.uuid, body.name)
    if not await check_whitelist(session, body.uuid):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "player removed")
    token, revoked_count = await issue(
        session, body.uuid, issued_ip=request.client.host if request.client else None
    )
    await session.commit()
    url = f"{_settings.web_base_url.rstrip('/')}/auth?token={token.token}"
    return TokenIssueResponse(
        login_url=url,
        expires_in=_settings.auth_token_ttl_seconds,
        previous_tokens_revoked=revoked_count,
        # 需求 4：!!PCH login 时后端顺便探前端，挂了则插件回执明确提示「前端未启用」
        frontend_online=(await probe_web(_settings.web_probe_url)).online,
    )


@router.post("/exchange", response_model=TokenExchangeResponse, summary="一次性 token 兑换 JWT 对")
async def post_exchange(
    body: TokenExchangeRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> TokenExchangeResponse:
    ip = request.client.host if request.client else None
    player = await exchange_token(session, body.token, exchanged_ip=ip)
    if player is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or used token")
    await session.commit()

    # get_or_create 已确保 player 有 web_account_id
    account = player.web_account
    if account is None:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "account missing")

    access = create_access_token(account.id, account.role, active_uuid=player.uuid)
    refresh, _ = create_refresh_token(account.id, account.role, active_uuid=player.uuid)
    return TokenExchangeResponse(
        access_token=access,
        refresh_token=refresh,
        player=PlayerBrief(uuid=player.uuid, name=player.current_name, role=account.role),
        account=_account_brief(account),
    )


@router.post(
    "/mod-code",
    response_model=ModAuthCodeIssueResponse,
    summary="签发一次性客户端模组授权码（Web JWT）",
)
async def post_mod_code(
    body: ModAuthCodeIssueRequest,
    request: Request,
    account: WebAccount = Depends(get_current_account),
    active_uuid: uuid.UUID | None = Depends(get_active_uuid_optional),
    session: AsyncSession = Depends(get_session),
) -> ModAuthCodeIssueResponse:
    """为已登录的 Web 会话签发短期一次性模组授权码（如 ``PCH-XXXX-XXXX``）。

    用于两类场景：
    1. ``!!PCH login`` 或 ``/mod-auth`` 浏览器自动回跳到本机 ``127.0.0.1``；
    2. 跨设备/回环受限时在网页复制授权码，回到游戏模组粘贴授权。
    临时账号（仅 ``!!PCH login``、未设密码）与永久账号均可签发。
    """
    resolved_uuid = active_uuid
    if resolved_uuid is None:
        players = await web_account_repo.list_players(session, account.id)
        if players:
            resolved_uuid = players[0].uuid

    record = await mod_auth_code_repo.issue_mod_auth_code(
        session,
        account_id=account.id,
        active_uuid=resolved_uuid,
        mod_id=body.mod_id,
        ttl_seconds=body.ttl_seconds,
        issued_ip=request.client.host if request.client else None,
    )
    await session.commit()
    return ModAuthCodeIssueResponse(
        code=record.code,
        mod_id=record.mod_id,
        expires_in=body.ttl_seconds,
        expires_at=record.expires_at,
    )


@router.post(
    "/mod-exchange",
    response_model=TokenExchangeResponse,
    summary="一次性客户端模组授权码兑换 JWT 对",
)
async def post_mod_exchange(
    body: ModAuthCodeExchangeRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> TokenExchangeResponse:
    """消费 ``/auth/mod-code`` 签发的一次性授权码，签发带 ``mod_id`` 的独立 JWT 对。"""
    ip = request.client.host if request.client else None
    if not mod_exchange_by_ip.check_and_record(ip):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "too many mod auth code attempts from this IP",
        )

    record = await mod_auth_code_repo.exchange_mod_auth_code(
        session, body.code, exchanged_ip=ip
    )
    if record is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "invalid, used, or expired mod auth code"
        )
    await session.commit()

    account = await web_account_repo.get_by_id(session, record.account_id)
    if account is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "account not found")

    player: Player | None = None
    if record.active_uuid is not None:
        player_stmt = select(Player).where(
            Player.uuid == record.active_uuid, Player.web_account_id == account.id
        )
        player = (await session.execute(player_stmt)).scalar_one_or_none()
    if player is None:
        players = await web_account_repo.list_players(session, account.id)
        player = players[0] if players else None

    active_uuid = player.uuid if player is not None else None
    extra = {"mod_id": record.mod_id}
    access = create_access_token(
        account.id, account.role, active_uuid=active_uuid, extra_claims=extra
    )
    refresh, _ = create_refresh_token(
        account.id, account.role, active_uuid=active_uuid, extra_claims=extra
    )
    mod_exchange_by_ip.reset(ip)
    return TokenExchangeResponse(
        access_token=access,
        refresh_token=refresh,
        player=(
            PlayerBrief(uuid=player.uuid, name=player.current_name, role=account.role)
            if player is not None
            else None
        ),
        account=_account_brief(account),
    )


@router.post("/refresh", response_model=TokenExchangeResponse, summary="续签 access token")
async def post_refresh(
    body: RefreshRequest,
    session: AsyncSession = Depends(get_session),
) -> TokenExchangeResponse:
    try:
        payload = decode_token(body.refresh_token)
    except pyjwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid refresh")
    if payload.get("type") != "refresh":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "wrong token type")

    # sub 现在是 account_id
    try:
        account_id = int(payload["sub"])
    except (ValueError, KeyError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid token subject")

    account = await web_account_repo.get_by_id(session, account_id)
    if account is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "account not found")

    mod_id = payload.get("mod_id")
    extra_claims = {"mod_id": mod_id} if isinstance(mod_id, str) and mod_id else None

    # active_uuid 可能不存在：① 无绑定玩家的托管管理账号（ADMIN_* env）——
    # token 天然无 claim，允许续签（player=None，issue #74）；② 旧格式 token
    # （账号有绑定玩家却无 claim）——拒绝让其重登
    active_uuid_str = payload.get("active_uuid")
    if not active_uuid_str:
        players = await web_account_repo.list_players(session, account.id)
        if players:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED, "legacy token, please re-login"
            )
        access = create_access_token(account.id, account.role, extra_claims=extra_claims)
        refresh, _ = create_refresh_token(
            account.id, account.role, extra_claims=extra_claims
        )
        return TokenExchangeResponse(
            access_token=access, refresh_token=refresh,
            player=None, account=_account_brief(account),
        )
    try:
        active_uuid = uuid.UUID(active_uuid_str)
    except ValueError:
        # 畸形 claim（签发端 bug / 伪造）→ 401，不裸抛 ValueError 变 500
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid active_uuid")

    # 验证 UUID 仍属于该账号
    player_stmt = select(Player).where(
        Player.uuid == active_uuid, Player.web_account_id == account_id
    )
    player = (await session.execute(player_stmt)).scalar_one_or_none()
    if player is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "player not bound to account")

    access = create_access_token(
        account.id, account.role, active_uuid=active_uuid, extra_claims=extra_claims
    )
    refresh, _ = create_refresh_token(
        account.id, account.role, active_uuid=active_uuid, extra_claims=extra_claims
    )
    return TokenExchangeResponse(
        access_token=access,
        refresh_token=refresh,
        player=PlayerBrief(uuid=player.uuid, name=player.current_name, role=account.role),
        account=_account_brief(account),
    )


@top_router.get("/me", response_model=MeResponse, summary="当前身份（账号 + 活跃 UUID）")
async def get_me(
    account: WebAccount = Depends(get_current_account),
    active_uuid: uuid.UUID | None = Depends(get_active_uuid_optional),
    session: AsyncSession = Depends(get_session),
) -> MeResponse:
    """返回当前账号 + 绑定 players + active_uuid（会话来源 UUID）。

    player-less 托管账号（ADMIN_* env）无 active_uuid → null、players=[]（issue #74）。
    """
    players = await web_account_repo.list_players(session, account.id)
    return MeResponse(
        account=_account_brief(account),
        players=[
            PlayerBrief(uuid=p.uuid, name=p.current_name, role=account.role)
            for p in players
        ],
        active_uuid=active_uuid,
    )


@top_router.get(
    "/me/contributions",
    response_model=MyContributionsResponse,
    summary="我的施工与材料贡献",
    responses={401: {"description": "需要有效的 Web 账号访问令牌"}},
)
async def get_my_contributions(
    account: WebAccount = Depends(get_current_account),
    session: AsyncSession = Depends(get_session),
    days: Annotated[int, Query(ge=1, le=365)] = home_repo.DAILY_DAYS,
    day: Annotated[date | None, Query(description="仅返回该北京时间日期的动态")] = None,
) -> MyContributionsResponse:
    daily, activity = await home_repo.get_contribution_timeline(session, account.id, days, day)
    materials = await home_repo.get_recent_materials(session, account.id)
    return MyContributionsResponse(
        daily=[
            DailyContribution(day=entry_day, net_blocks=net, activity_count=count)
            for entry_day, net, count in daily
        ],
        materials=[
            MaterialContribution(
                sheet_id=sheet_id,
                sheet_title=title,
                item_name=item_name,
                quantity=quantity,
                row_updated_at=updated_at,
            )
            for sheet_id, title, item_name, quantity, updated_at in materials
        ],
        activity=[
            ContributionActivity(day=entry_day, kind=kind, sheet_id=sheet_id, sheet_title=title)
            for entry_day, kind, sheet_id, title in activity
        ],
    )


@top_router.get(
    "/me/project-progress",
    response_model=list[ProjectProgress],
    summary="批量读取首页项目进度",
    responses={401: {"description": "需要有效的 Web 账号访问令牌"}},
)
async def get_my_project_progress(
    sheet_ids: Annotated[list[ProjectProgressSheetId], Query(min_length=1, max_length=4)],
    _account: WebAccount = Depends(get_current_account),
    session: AsyncSession = Depends(get_session),
) -> list[ProjectProgress]:
    rows = await home_repo.get_project_progress(session, sheet_ids)
    return [
        ProjectProgress(sheet_id=sheet_id, status=phase, completed=completed, required=required)
        for sheet_id, phase, completed, required in rows
    ]


@top_router.get("/me/last_sheet", response_model=LastSheetResponse, summary="我最近访问的表")
async def get_my_last_sheet(
    player: Player = Depends(get_current_player),
    session: AsyncSession = Depends(get_session),
) -> LastSheetResponse:
    sheet_id = await get_last_sheet(session, player.uuid)
    return LastSheetResponse(sheet_id=sheet_id)
