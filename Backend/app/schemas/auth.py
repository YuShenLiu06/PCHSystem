from datetime import datetime
import uuid
from pydantic import BaseModel, Field


class TokenIssueRequest(BaseModel):
    uuid: uuid.UUID
    name: str


class TokenIssueResponse(BaseModel):
    login_url: str
    expires_in: int
    previous_tokens_revoked: int
    # 需求 4：后端探 web 可达性上报，供插件 !!PCH login 回执提示「前端未启用」。
    # None = 后端未配 WEB_PROBE_URL（旧版/未探）；True/False = 已探结论
    frontend_online: bool | None = None


class TokenExchangeRequest(BaseModel):
    token: uuid.UUID


class AccountBrief(BaseModel):
    """Web 账号摘要（与前端 Frontend/src/api/identity.ts AccountBrief 对齐）。"""
    id: int
    is_temporary: bool
    username: str | None = None
    display_name: str | None = None
    role: str


class PlayerBrief(BaseModel):
    uuid: uuid.UUID
    name: str
    role: str


class TokenExchangeResponse(BaseModel):
    """exchange / login / register / claim-bind 共用 shape（前端 AuthResponse）。

    player 永久账号必有至少一个绑定 player（!!PCH login 即自动挂临时账号）；
    register/claim 边界场景下若暂无 player 允许 None，由调用方保证语义。
    """
    access_token: str
    refresh_token: str
    token_type: str = "Bearer"
    player: PlayerBrief | None = None
    account: AccountBrief


class RefreshRequest(BaseModel):
    refresh_token: str


class MeResponse(BaseModel):
    """当前身份响应（升级为 account + players + active_uuid）。

    active_uuid 可空：player-less 托管管理账号（ADMIN_* env）无会话来源
    UUID（issue #74）。
    """
    account: AccountBrief
    players: list[PlayerBrief]
    active_uuid: uuid.UUID | None


class LastSheetResponse(BaseModel):
    sheet_id: int | None


class ModAuthCodeIssueRequest(BaseModel):
    """签发一次性客户端模组授权码请求。"""

    mod_id: str = Field(
        default="voxelmap",
        min_length=1,
        max_length=64,
        pattern=r"^[a-zA-Z0-9._-]+$",
        description="模组标识（写入 JWT extra claim，如 voxelmap）",
    )
    ttl_seconds: int = Field(
        default=300,
        ge=30,
        le=600,
        description="授权码有效期（秒），默认 300s，浏览器自动回跳可传 60~120s",
    )


class ModAuthCodeIssueResponse(BaseModel):
    """一次性客户端模组授权码响应。"""

    code: str
    mod_id: str
    expires_in: int
    expires_at: datetime


class ModAuthCodeExchangeRequest(BaseModel):
    """客户端模组提交一次性授权码换取 JWT 对。"""

    code: str = Field(min_length=4, max_length=32)
