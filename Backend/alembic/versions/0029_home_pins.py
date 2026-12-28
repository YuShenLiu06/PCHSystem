"""新增账号首页置顶项目。

Revision ID: 0029_home_pins
Revises: 0028_waypoint_subscriptions
"""

import sqlalchemy as sa
from alembic import op

revision = "0029_home_pins"
down_revision = "0028_waypoint_subscriptions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "home_pins",
        sa.Column("account_id", sa.BigInteger(), primary_key=True),
        sa.Column("sheet_id", sa.BigInteger(), primary_key=True),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.ForeignKeyConstraint(["account_id"], ["users.web_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["sheet_id"], ["sheets.sheets.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("account_id", "position", name="uq_home_pins_account_position"),
        sa.CheckConstraint("position BETWEEN 0 AND 3", name="ck_home_pins_position"),
        schema="users",
    )
    op.create_index("ix_home_pins_sheet", "home_pins", ["sheet_id"], schema="users")


def downgrade() -> None:
    op.drop_table("home_pins", schema="users")
