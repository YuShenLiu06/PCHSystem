"""全服世界地图模块 ORM（worldmap schema，迁移 0025_worldmap）。

设计要点：
- **数据库只存磁盘地址索引与轻量元数据**，瓦片 PNG/WebP 二进制放独立卷 ``MAP_DATA_ROOT``
  （绝不塞 PG BYTEA 拖慢 ``pg_dump``，也不混入 ``ARCHIVE_ROOT``）。
- **MC 原生区块坐标**：``lit_chunks`` 直接用 ``(dimension_id, cx, cz)`` 逐行存储，
  附固定网格索引 ``(tx = cx >> 4, ty = cz >> 4)`` 对齐 256×256 瓦片。
- **身份主锚（R-5）**：所有贡献者与标点归属锚 ``users.web_accounts.id``，防离线改名换 UUID。
- **版本管理**：``tiles`` 存当前生效指针，``tile_versions`` append-only 存不可变快照历史，
  支持历史预览与一键回滚。
- **固定周期按最新时间覆盖**：``render_runs`` 记录每次定时/手动渲染覆盖批次。
- **标点三态隔离**：``waypoints.visibility`` ∈ ``{'public', 'personal', 'shared'}``，
  带 ``deleted_at`` 软删除墓碑供客户端增量同步。
- **零积分耦合 / 零生物雷达**：与 ``scoring`` 无任何关联，不含实体实时坐标字段。
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class MapDimension(Base):
    """地图维度目录（worldmap.dimensions）。"""

    __tablename__ = "dimensions"
    __table_args__ = (
        UniqueConstraint("dimension_key", name="uq_worldmap_dimensions_key"),
        {"schema": "worldmap"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    dimension_key: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    head_revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default="0"
    )
    min_cx: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    max_cx: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    min_cz: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    max_cz: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )


class LitChunk(Base):
    """已点亮区块索引与贡献归属（worldmap.lit_chunks）。

    直接使用 MC 原生区块坐标 ``(cx, cz)``；``(tx, ty) = (cx >> 4, cz >> 4)`` 为固定瓦片格索引。
    按最新时间戳覆盖：当同一区块收到更新的 ``last_contributed_at`` 时更新贡献者与 ``dirty=True``，
    待固定时间渲染周期按最新状态重绘覆盖并递增瓦片版本。
    """

    __tablename__ = "lit_chunks"
    __table_args__ = (
        UniqueConstraint("dimension_id", "cx", "cz", name="uq_worldmap_lit_chunks_coord"),
        Index("ix_worldmap_lit_chunks_tile", "dimension_id", "tx", "ty"),
        Index("ix_worldmap_lit_chunks_dirty", "dimension_id", "dirty"),
        Index("ix_worldmap_lit_chunks_rev", "dimension_id", "revision"),
        {"schema": "worldmap"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    dimension_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("worldmap.dimensions.id", ondelete="CASCADE"),
        nullable=False,
    )
    cx: Mapped[int] = mapped_column(Integer, nullable=False)
    cz: Mapped[int] = mapped_column(Integer, nullable=False)
    tx: Mapped[int] = mapped_column(Integer, nullable=False)
    ty: Mapped[int] = mapped_column(Integer, nullable=False)
    first_contributor_account_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("users.web_accounts.id", ondelete="SET NULL"),
        nullable=True,
    )
    last_contributor_account_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("users.web_accounts.id", ondelete="SET NULL"),
        nullable=True,
    )
    first_lit_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    last_contributed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    last_rendered_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    dirty: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default="1"
    )


class MapTile(Base):
    """当前生效瓦片的磁盘路径索引（worldmap.tiles）。

    ``z=0`` 为 1:1 原始 256×256 瓦片（覆盖 16×16 区块）；``z=-1..-4`` 为四叉树缩略金字塔。
    ``file_path`` 为相对 ``MAP_DATA_ROOT`` 的 POSIX 路径，指向内容寻址不可变 PNG 文件。
    """

    __tablename__ = "tiles"
    __table_args__ = (
        UniqueConstraint("dimension_id", "z", "tx", "ty", name="uq_worldmap_tiles_coord"),
        Index("ix_worldmap_tiles_rev", "dimension_id", "z", "revision"),
        {"schema": "worldmap"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    dimension_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("worldmap.dimensions.id", ondelete="CASCADE"),
        nullable=False,
    )
    z: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    tx: Mapped[int] = mapped_column(Integer, nullable=False)
    ty: Mapped[int] = mapped_column(Integer, nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default="1"
    )
    lit_chunk_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    last_contributor_account_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("users.web_accounts.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )


class MapTileVersion(Base):
    """瓦片版本历史表（worldmap.tile_versions，append-only 快照索引）。"""

    __tablename__ = "tile_versions"
    __table_args__ = (
        UniqueConstraint("tile_id", "version_no", name="uq_worldmap_tile_versions_no"),
        Index(
            "ix_worldmap_tile_versions_coord",
            "dimension_id",
            "z",
            "tx",
            "ty",
            "version_no",
        ),
        CheckConstraint(
            "trigger_reason IN ('scheduled', 'manual', 'client_sync', 'rollback')",
            name="ck_worldmap_tile_versions_reason",
        ),
        CheckConstraint(
            "storage_kind IN ('full', 'reverse_delta')",
            name="ck_worldmap_tile_versions_storage_kind",
        ),
        {"schema": "worldmap"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tile_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("worldmap.tiles.id", ondelete="CASCADE"),
        nullable=False,
    )
    dimension_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("worldmap.dimensions.id", ondelete="CASCADE"),
        nullable=False,
    )
    z: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    tx: Mapped[int] = mapped_column(Integer, nullable=False)
    ty: Mapped[int] = mapped_column(Integer, nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    storage_kind: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="full"
    )
    changed_pixels: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    file_size_bytes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    lit_chunk_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    contributor_account_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("users.web_accounts.id", ondelete="SET NULL"),
        nullable=True,
    )
    trigger_reason: Mapped[str] = mapped_column(Text, nullable=False)
    source_timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )


class MapWaypoint(Base):
    """地图标点（worldmap.waypoints）。

    严格三态作用域：
    - ``public``：全服公共标点（全员可见，本人或 admin 可改/删）
    - ``personal``：个人标点（仅本人可见、可改/删，绝不泄露给他人）
    - ``shared``：玩家主动分享标点（供他人选择性订阅，仅本人或 admin 可改/删）
    """

    __tablename__ = "waypoints"
    __table_args__ = (
        CheckConstraint(
            "visibility IN ('public', 'personal', 'shared')",
            name="ck_worldmap_waypoints_visibility",
        ),
        Index("ix_worldmap_waypoints_vis", "dimension_id", "visibility", "deleted_at"),
        Index("ix_worldmap_waypoints_owner", "owner_account_id", "visibility", "deleted_at"),
        Index("ix_worldmap_waypoints_rev", "dimension_id", "revision"),
        {"schema": "worldmap"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    dimension_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("worldmap.dimensions.id", ondelete="CASCADE"),
        nullable=False,
    )
    owner_account_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.web_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    visibility: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    x: Mapped[int] = mapped_column(Integer, nullable=False)
    y: Mapped[int] = mapped_column(Integer, nullable=False, server_default="64")
    z: Mapped[int] = mapped_column(Integer, nullable=False)
    color: Mapped[str] = mapped_column(Text, nullable=False, server_default="#4ade80")
    icon: Mapped[str] = mapped_column(Text, nullable=False, server_default="pin")
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default="1"
    )
    deleted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )


class MapWaypointSubscription(Base):
    """账号对其他玩家共享标点的订阅。"""

    __tablename__ = "waypoint_subscriptions"
    __table_args__ = (
        Index("ix_worldmap_waypoint_subscriptions_waypoint", "waypoint_id"),
        {"schema": "worldmap"},
    )

    account_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.web_accounts.id", ondelete="CASCADE"), primary_key=True
    )
    waypoint_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("worldmap.waypoints.id", ondelete="CASCADE"), primary_key=True
    )


class MapRenderRun(Base):
    """固定周期渲染与最新时间覆盖执行记录（worldmap.render_runs）。"""

    __tablename__ = "render_runs"
    __table_args__ = (
        CheckConstraint(
            "trigger_reason IN ('scheduled', 'manual')",
            name="ck_worldmap_render_runs_reason",
        ),
        CheckConstraint(
            "status IN ('running', 'completed', 'failed')",
            name="ck_worldmap_render_runs_status",
        ),
        Index("ix_worldmap_render_runs_started", "started_at"),
        {"schema": "worldmap"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    trigger_reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    triggered_by_account_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("users.web_accounts.id", ondelete="SET NULL"),
        nullable=True,
    )
    chunks_processed: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    tiles_updated: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    new_versions_created: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    finished_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
