"""新增账号级地图标点订阅表。

Revision ID: 0028_waypoint_subscriptions
Revises: 0027_mod_auth_codes
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0028_waypoint_subscriptions"
down_revision = "0027_mod_auth_codes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "waypoint_subscriptions",
        sa.Column("account_id", sa.BigInteger(), primary_key=True),
        sa.Column("waypoint_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.ForeignKeyConstraint(["account_id"], ["users.web_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["waypoint_id"], ["worldmap.waypoints.id"], ondelete="CASCADE"),
        schema="worldmap",
    )
    op.create_index(
        "ix_worldmap_waypoint_subscriptions_waypoint",
        "waypoint_subscriptions",
        ["waypoint_id"],
        schema="worldmap",
    )


def downgrade() -> None:
    op.drop_table("waypoint_subscriptions", schema="worldmap")
