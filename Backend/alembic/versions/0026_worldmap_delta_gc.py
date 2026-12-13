"""worldmap tile_versions 增量像素 Diff 元数据与存储体积统计列

Revision ID: 0026_worldmap_delta_gc
Revises: 0025_worldmap
Create Date: 2026-12-13
"""
import sqlalchemy as sa
from alembic import op


revision = "0026_worldmap_delta_gc"
down_revision = "0025_worldmap"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "tile_versions",
        sa.Column("storage_kind", sa.Text(), server_default="full", nullable=False),
        schema="worldmap",
    )
    op.add_column(
        "tile_versions",
        sa.Column("changed_pixels", sa.Integer(), nullable=True),
        schema="worldmap",
    )
    op.add_column(
        "tile_versions",
        sa.Column("file_size_bytes", sa.Integer(), nullable=True),
        schema="worldmap",
    )
    op.create_check_constraint(
        "ck_worldmap_tile_versions_storage_kind",
        "tile_versions",
        "storage_kind IN ('full', 'reverse_delta')",
        schema="worldmap",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_worldmap_tile_versions_storage_kind",
        "tile_versions",
        schema="worldmap",
        type_="check",
    )
    op.drop_column("tile_versions", "file_size_bytes", schema="worldmap")
    op.drop_column("tile_versions", "changed_pixels", schema="worldmap")
    op.drop_column("tile_versions", "storage_kind", schema="worldmap")
