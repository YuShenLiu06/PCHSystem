"""worldmap schema（全服共享地图雏形：点亮区块、磁盘瓦片索引、版本管理、三态标点、定时渲染记录）

Revision ID: 0025_worldmap
Revises: 0024_score_ledger
Create Date: 2026-12-13
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID as PG_UUID


revision = "0025_worldmap"
down_revision = "0024_score_ledger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS worldmap")

    op.create_table(
        "dimensions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("dimension_key", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("head_revision", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("min_cx", sa.Integer(), nullable=True),
        sa.Column("max_cx", sa.Integer(), nullable=True),
        sa.Column("min_cz", sa.Integer(), nullable=True),
        sa.Column("max_cz", sa.Integer(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dimension_key", name="uq_worldmap_dimensions_key"),
        schema="worldmap",
    )

    op.create_table(
        "lit_chunks",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "dimension_id",
            sa.BigInteger(),
            sa.ForeignKey("worldmap.dimensions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("cx", sa.Integer(), nullable=False),
        sa.Column("cz", sa.Integer(), nullable=False),
        sa.Column("tx", sa.Integer(), nullable=False),
        sa.Column("ty", sa.Integer(), nullable=False),
        sa.Column(
            "first_contributor_account_id",
            sa.BigInteger(),
            sa.ForeignKey("users.web_accounts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "last_contributor_account_id",
            sa.BigInteger(),
            sa.ForeignKey("users.web_accounts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "first_lit_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_contributed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_rendered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dirty", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("revision", sa.BigInteger(), server_default="1", nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "dimension_id", "cx", "cz", name="uq_worldmap_lit_chunks_coord"
        ),
        schema="worldmap",
    )
    op.create_index(
        "ix_worldmap_lit_chunks_tile",
        "lit_chunks",
        ["dimension_id", "tx", "ty"],
        schema="worldmap",
    )
    op.create_index(
        "ix_worldmap_lit_chunks_dirty",
        "lit_chunks",
        ["dimension_id", "dirty"],
        schema="worldmap",
    )
    op.create_index(
        "ix_worldmap_lit_chunks_rev",
        "lit_chunks",
        ["dimension_id", "revision"],
        schema="worldmap",
    )

    op.create_table(
        "tiles",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "dimension_id",
            sa.BigInteger(),
            sa.ForeignKey("worldmap.dimensions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("z", sa.SmallInteger(), nullable=False),
        sa.Column("tx", sa.Integer(), nullable=False),
        sa.Column("ty", sa.Integer(), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("version_no", sa.Integer(), server_default="1", nullable=False),
        sa.Column("revision", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("lit_chunk_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "last_contributor_account_id",
            sa.BigInteger(),
            sa.ForeignKey("users.web_accounts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "dimension_id", "z", "tx", "ty", name="uq_worldmap_tiles_coord"
        ),
        schema="worldmap",
    )
    op.create_index(
        "ix_worldmap_tiles_rev",
        "tiles",
        ["dimension_id", "z", "revision"],
        schema="worldmap",
    )

    op.create_table(
        "tile_versions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "tile_id",
            sa.BigInteger(),
            sa.ForeignKey("worldmap.tiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "dimension_id",
            sa.BigInteger(),
            sa.ForeignKey("worldmap.dimensions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("z", sa.SmallInteger(), nullable=False),
        sa.Column("tx", sa.Integer(), nullable=False),
        sa.Column("ty", sa.Integer(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("lit_chunk_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "contributor_account_id",
            sa.BigInteger(),
            sa.ForeignKey("users.web_accounts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("trigger_reason", sa.Text(), nullable=False),
        sa.Column(
            "source_timestamp",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tile_id", "version_no", name="uq_worldmap_tile_versions_no"
        ),
        sa.CheckConstraint(
            "trigger_reason IN ('scheduled', 'manual', 'client_sync', 'rollback')",
            name="ck_worldmap_tile_versions_reason",
        ),
        schema="worldmap",
    )
    op.create_index(
        "ix_worldmap_tile_versions_coord",
        "tile_versions",
        ["dimension_id", "z", "tx", "ty", "version_no"],
        schema="worldmap",
    )

    op.create_table(
        "waypoints",
        sa.Column("id", PG_UUID(as_uuid=True), nullable=False),
        sa.Column(
            "dimension_id",
            sa.BigInteger(),
            sa.ForeignKey("worldmap.dimensions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "owner_account_id",
            sa.BigInteger(),
            sa.ForeignKey("users.web_accounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("visibility", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("x", sa.Integer(), nullable=False),
        sa.Column("y", sa.Integer(), server_default="64", nullable=False),
        sa.Column("z", sa.Integer(), nullable=False),
        sa.Column("color", sa.Text(), server_default="#4ade80", nullable=False),
        sa.Column("icon", sa.Text(), server_default="pin", nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("revision", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "visibility IN ('public', 'personal', 'shared')",
            name="ck_worldmap_waypoints_visibility",
        ),
        schema="worldmap",
    )
    op.create_index(
        "ix_worldmap_waypoints_vis",
        "waypoints",
        ["dimension_id", "visibility", "deleted_at"],
        schema="worldmap",
    )
    op.create_index(
        "ix_worldmap_waypoints_owner",
        "waypoints",
        ["owner_account_id", "visibility", "deleted_at"],
        schema="worldmap",
    )
    op.create_index(
        "ix_worldmap_waypoints_rev",
        "waypoints",
        ["dimension_id", "revision"],
        schema="worldmap",
    )

    op.create_table(
        "render_runs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("trigger_reason", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "triggered_by_account_id",
            sa.BigInteger(),
            sa.ForeignKey("users.web_accounts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("chunks_processed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("tiles_updated", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "new_versions_created", sa.Integer(), server_default="0", nullable=False
        ),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "trigger_reason IN ('scheduled', 'manual')",
            name="ck_worldmap_render_runs_reason",
        ),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'failed')",
            name="ck_worldmap_render_runs_status",
        ),
        schema="worldmap",
    )
    op.create_index(
        "ix_worldmap_render_runs_started",
        "render_runs",
        ["started_at"],
        schema="worldmap",
    )


def downgrade() -> None:
    op.drop_table("render_runs", schema="worldmap")
    op.drop_table("waypoints", schema="worldmap")
    op.drop_table("tile_versions", schema="worldmap")
    op.drop_table("tiles", schema="worldmap")
    op.drop_table("lit_chunks", schema="worldmap")
    op.drop_table("dimensions", schema="worldmap")
    op.execute("DROP SCHEMA IF EXISTS worldmap")
