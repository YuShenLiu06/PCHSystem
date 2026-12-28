"""全服世界地图 Pydantic Schemas（worldmap 域）。"""
from __future__ import annotations

import re
import uuid
from datetime import datetime
from ipaddress import IPv4Address, IPv6Address
from typing import Literal, Optional

from pydantic import BaseModel, Field, StrictBool, field_validator

WaypointVisibility = Literal["public", "personal", "shared"]
TileTriggerReason = Literal["scheduled", "manual", "client_sync", "rollback"]
TileStorageKind = Literal["full", "reverse_delta"]
RenderEngine = Literal["auto", "rust", "python"]

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_DIM_KEY_RE = re.compile(r"^[a-z0-9_.-]+:[a-z0-9_/.-]+$")


def normalize_dimension_key(raw: str) -> str:
    """规范化维度 key（支持简写 overworld/the_nether/the_end 补 minecraft: 前缀）。"""
    cleaned = raw.strip().lower()
    if ":" not in cleaned:
        cleaned = f"minecraft:{cleaned}"
    if not _DIM_KEY_RE.match(cleaned) or len(cleaned) > 128:
        raise ValueError(f"invalid dimension_key: {raw!r}")
    return cleaned


class SyncServerEndpoint(BaseModel):
    host: str
    port: int


class RegisteredEndpoint(SyncServerEndpoint, extra="forbid"):
    port: int = Field(default=25565, strict=True, ge=1, le=65535)
    shared_proxy: StrictBool = False

    @field_validator("host")
    @classmethod
    def normalize_host(cls, host: str) -> str:
        if not host.isascii() or "%" in host:
            raise ValueError("请使用 ASCII 域名或不含区域标识的 IP")
        if ":" in host:
            if host.startswith("[") and host.endswith("]"):
                host = host[1:-1]
            address = IPv6Address(host)
            if address.ipv4_mapped is not None:
                raise ValueError("请直接登记 IPv4 地址，不支持映射到 IPv6 的写法")
            return str(address)
        host = host.lower().removesuffix(".")
        if re.fullmatch(r"[0-9.]+", host):
            return str(IPv4Address(host))
        if len(host) > 253 or any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in host.split(".")
        ):
            raise ValueError("游戏入口的主机名无效")
        return host


class RegisteredServer(BaseModel, extra="forbid"):
    map_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    kind: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    enabled: StrictBool = False
    endpoints: list[RegisteredEndpoint] = Field(min_length=1, max_length=128)


class ServerDirectoryUpdate(BaseModel, extra="forbid"):
    servers: list[RegisteredServer] = Field(max_length=64)

    @field_validator("servers")
    @classmethod
    def validate_servers(cls, servers: list[RegisteredServer]) -> list[RegisteredServer]:
        map_ids: set[str] = set()
        reserved_addresses: set[tuple[str, int]] = set()
        for server in servers:
            if server.map_id in map_ids:
                raise ValueError("同一地图的线路请合并登记")
            map_ids.add(server.map_id)
            if server.enabled and (server.map_id, server.kind) != ("main", "survival"):
                raise ValueError("当前仅支持启用 main 生存地图")
            for endpoint in server.endpoints:
                key = endpoint.host, endpoint.port
                if key in reserved_addresses:
                    raise ValueError("游戏入口重复或跨地图冲突")
                reserved_addresses.add(key)
        return servers


class ServerDirectory(ServerDirectoryUpdate):
    revision: int = Field(strict=True, ge=0)


class SyncServer(BaseModel):
    map_id: Literal["main"]
    kind: Literal["survival"]
    endpoints: list[SyncServerEndpoint]


class SyncServerDirectory(BaseModel):
    revision: int
    ttl_seconds: int
    servers: list[SyncServer]


class WorldMapSettings(BaseModel):
    sync_enabled: bool = True
    auto_render_enabled: bool = True
    refresh_interval_seconds: int = Field(default=300, ge=10, le=86400)
    max_chunks_per_sync: int = Field(default=2048, ge=16, le=16384)
    enable_pixel_delta: bool = True
    version_retention_count: int = Field(default=20, ge=1, le=500)
    version_retention_days: int = Field(default=30, ge=1, le=3650)
    gc_interval_hours: int = Field(default=24, ge=1, le=720)
    render_engine: RenderEngine = "auto"
    rust_renderer_available: bool = False
    server_directory: ServerDirectory | None = Field(
        default=None, exclude_if=lambda value: value is None, description="仅管理员 JWT 可见"
    )


class WorldMapSettingsUpdate(BaseModel):
    sync_enabled: Optional[bool] = None
    auto_render_enabled: Optional[bool] = None
    refresh_interval_seconds: Optional[int] = Field(default=None, ge=10, le=86400)
    max_chunks_per_sync: Optional[int] = Field(default=None, ge=16, le=16384)
    enable_pixel_delta: Optional[bool] = None
    version_retention_count: Optional[int] = Field(default=None, ge=1, le=500)
    version_retention_days: Optional[int] = Field(default=None, ge=1, le=3650)
    gc_interval_hours: Optional[int] = Field(default=None, ge=1, le=720)
    render_engine: Optional[RenderEngine] = None
    server_directory: ServerDirectoryUpdate | None = None


class WorldMapStorageStats(BaseModel):
    total_versions: int = 0
    full_versions: int = 0
    delta_versions: int = 0
    total_bytes: int = 0


class WorldMapGcResponse(BaseModel):
    versions_pruned: int
    files_deleted: int
    bytes_freed: int
    tmp_files_cleaned: int


class RenderRunBrief(BaseModel):
    id: int
    trigger_reason: Literal["scheduled", "manual"]
    status: Literal["running", "completed", "failed"]
    triggered_by_name: Optional[str] = None
    chunks_processed: int
    tiles_updated: int
    new_versions_created: int
    error_message: Optional[str] = None
    started_at: datetime
    finished_at: Optional[datetime] = None


class DimensionSummary(BaseModel):
    dimension_key: str
    display_name: str
    head_revision: int
    lit_chunk_count: int
    tile_count_z0: int
    min_cx: Optional[int] = None
    max_cx: Optional[int] = None
    min_cz: Optional[int] = None
    max_cz: Optional[int] = None
    updated_at: datetime


class WorldsOverviewResponse(BaseModel):
    dimensions: list[DimensionSummary]
    world_source_configured: bool
    map_data_configured: bool
    settings: WorldMapSettings
    last_render_run: Optional[RenderRunBrief] = None
    next_scheduled_at: Optional[datetime] = None
    scheduler_state: Literal["running", "paused_no_players", "disabled"] = "running"
    online_players: Optional[int] = None


class TileEntry(BaseModel):
    z: int
    tx: int
    ty: int
    file_path: str
    content_hash: str
    version_no: int
    revision: int
    lit_chunk_count: int
    last_contributor_account_id: Optional[int] = None
    last_contributor_name: Optional[str] = None
    updated_at: datetime


class TileListResponse(BaseModel):
    dimension_key: str
    z: int
    head_revision: int
    tiles: list[TileEntry]


class TileBatchCoord(BaseModel):
    tx: int
    ty: int


class TileBatchRequest(BaseModel):
    z: int = Field(default=0, ge=-4, le=0)
    tiles: list[TileBatchCoord] = Field(..., min_length=1, max_length=64)


class ChunkAttribution(BaseModel):
    cx: int
    cz: int
    tx: int
    ty: int
    contributor_account_id: Optional[int] = None
    contributor_name: Optional[str] = None
    first_contributor_name: Optional[str] = None
    first_lit_at: datetime
    last_contributed_at: datetime
    last_rendered_at: Optional[datetime] = None
    dirty: bool
    revision: int
    tile_version: Optional[int] = None
    tile_file_path: Optional[str] = None


class ChunkMetaResponse(BaseModel):
    dimension_key: str
    chunks: list[ChunkAttribution]


class TileVersionEntry(BaseModel):
    id: int
    dimension_key: str
    z: int
    tx: int
    ty: int
    version_no: int
    revision: int
    file_path: str
    content_hash: str
    storage_kind: TileStorageKind = "full"
    changed_pixels: Optional[int] = None
    file_size_bytes: Optional[int] = None
    lit_chunk_count: int
    contributor_account_id: Optional[int] = None
    contributor_name: Optional[str] = None
    trigger_reason: TileTriggerReason
    source_timestamp: datetime
    note: Optional[str] = None
    created_at: datetime
    is_current: bool


class TileVersionListResponse(BaseModel):
    dimension_key: str
    versions: list[TileVersionEntry]


class TileRollbackRequest(BaseModel):
    target_version_no: int = Field(ge=1)
    note: Optional[str] = Field(default=None, max_length=200)


class TileRollbackResponse(BaseModel):
    dimension_key: str
    z: int
    tx: int
    ty: int
    new_version_no: int
    rolled_back_to_version_no: int
    file_path: str
    content_hash: str


class ChunkReportItem(BaseModel):
    cx: int = Field(ge=-1_875_000, le=1_875_000)
    cz: int = Field(ge=-1_875_000, le=1_875_000)
    observed_at: Optional[datetime] = None


class ChunkSyncRequest(BaseModel):
    dimension_key: str = "minecraft:overworld"
    chunks: list[ChunkReportItem] = Field(min_length=1)

    @field_validator("dimension_key")
    @classmethod
    def _norm_dim(cls, v: str) -> str:
        return normalize_dimension_key(v)


class ChunkSyncResponse(BaseModel):
    dimension_key: str
    newly_lit: int
    updated_latest: int
    ignored_older: int
    head_revision: int


class WaypointItem(BaseModel):
    id: uuid.UUID
    dimension_key: str
    owner_account_id: int
    owner_name: str
    visibility: WaypointVisibility
    name: str
    x: int
    y: int
    z: int
    color: str
    icon: str
    description: Optional[str] = None
    content_hash: str
    revision: int
    is_mine: bool
    can_edit: bool
    is_subscribed: bool = False
    deleted_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class WaypointListResponse(BaseModel):
    waypoints: list[WaypointItem]


class WaypointCreateRequest(BaseModel):
    id: Optional[uuid.UUID] = None
    dimension_key: str = "minecraft:overworld"
    visibility: WaypointVisibility = "personal"
    name: str = Field(min_length=1, max_length=80)
    x: int = Field(ge=-30_000_000, le=30_000_000)
    y: Optional[int] = Field(default=None, ge=-2048, le=4096)
    z: int = Field(ge=-30_000_000, le=30_000_000)
    color: str = "#4ade80"
    icon: str = Field(default="pin", min_length=1, max_length=32)
    description: Optional[str] = Field(default=None, max_length=300)

    @field_validator("dimension_key")
    @classmethod
    def _norm_dim(cls, v: str) -> str:
        return normalize_dimension_key(v)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("waypoint name cannot be blank")
        return s

    @field_validator("color")
    @classmethod
    def _check_color(cls, v: str) -> str:
        if not _HEX_COLOR_RE.match(v):
            raise ValueError("color must be #RRGGBB")
        return v.lower()


class WaypointUpdateRequest(BaseModel):
    visibility: Optional[WaypointVisibility] = None
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    x: Optional[int] = Field(default=None, ge=-30_000_000, le=30_000_000)
    y: Optional[int] = Field(default=None, ge=-2048, le=4096)
    z: Optional[int] = Field(default=None, ge=-30_000_000, le=30_000_000)
    color: Optional[str] = None
    icon: Optional[str] = Field(default=None, min_length=1, max_length=32)
    description: Optional[str] = Field(default=None, max_length=300)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        if not s:
            raise ValueError("waypoint name cannot be blank")
        return s

    @field_validator("color")
    @classmethod
    def _check_color(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        if not _HEX_COLOR_RE.match(v):
            raise ValueError("color must be #RRGGBB")
        return v.lower()


class WaypointSubscriptionRequest(BaseModel):
    subscribed: bool


class WaypointSyncUpsertItem(BaseModel):
    id: Optional[uuid.UUID] = None
    visibility: WaypointVisibility = "public"
    name: str = Field(min_length=1, max_length=80)
    x: int = Field(ge=-30_000_000, le=30_000_000)
    y: int = Field(default=64, ge=-2048, le=4096)
    z: int = Field(ge=-30_000_000, le=30_000_000)
    color: str = "#4ade80"
    icon: str = Field(default="pin", min_length=1, max_length=32)
    description: Optional[str] = Field(default=None, max_length=300)

    @field_validator("color")
    @classmethod
    def _check_color(cls, v: str) -> str:
        if not _HEX_COLOR_RE.match(v):
            raise ValueError("color must be #RRGGBB")
        return v.lower()


class WaypointSyncRequest(BaseModel):
    dimension_key: str = "minecraft:overworld"
    since_rev: int = Field(default=0, ge=0)
    upserts: list[WaypointSyncUpsertItem] = Field(default_factory=list, max_length=200)
    delete_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)

    @field_validator("dimension_key")
    @classmethod
    def _norm_dim(cls, v: str) -> str:
        return normalize_dimension_key(v)


class WaypointSyncResponse(BaseModel):
    dimension_key: str
    head_revision: int
    upserted: int
    deleted: int
    remote_changes: list[WaypointItem]


class SyncManifestResponse(BaseModel):
    dimension_key: str
    head_revision: int
    changed_tiles: list[TileEntry]
    changed_waypoints: list[WaypointItem]
    waypoint_snapshot: bool = False
    waypoint_publication: bool = True
    waypoint_writes_enabled: bool


class RenderNowRequest(BaseModel):
    dimension_key: Optional[str] = None
    force: bool = False
    discover_from_world: bool = False
    background: bool = False

    @field_validator("dimension_key")
    @classmethod
    def _norm_dim(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not v.strip():
            return None
        return normalize_dimension_key(v)


class RenderProgressResponse(BaseModel):
    running: bool = False
    phase: Literal["idle", "scanning", "rendering", "pyramid", "completed", "failed"] = "idle"
    current_dimension: Optional[str] = None
    total_tiles: int = 0
    done_tiles: int = 0
    chunks_processed: int = 0
    tiles_updated: int = 0
    new_versions_created: int = 0
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    error_message: Optional[str] = None


SchedulerState = Literal["running", "paused_no_players", "disabled"]


class ServerPresenceRequest(BaseModel):
    """MCDR 插件上报的服务器在线玩家数与运行状态（零坐标/零雷达）。"""

    online_players: int = Field(ge=0, le=10000)
    server_running: bool = True


class ServerPresenceResponse(BaseModel):
    online_players: int
    server_running: bool
    scheduler_state: SchedulerState
    next_scheduled_at: Optional[datetime] = None


class RenderSettingsResponse(BaseModel):
    settings: WorldMapSettings
    recent_runs: list[RenderRunBrief]
    next_scheduled_at: Optional[datetime] = None
    scheduler_state: SchedulerState = "running"
    online_players: Optional[int] = None
    world_source_configured: bool
    map_data_configured: bool
    storage_stats: WorldMapStorageStats = Field(default_factory=WorldMapStorageStats)
