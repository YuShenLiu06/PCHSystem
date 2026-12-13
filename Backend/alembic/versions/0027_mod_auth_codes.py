"""新增客户端模组一次性授权码表 users.mod_auth_codes

Revision ID: 0027_mod_auth_codes
Revises: 0026_worldmap_delta_gc
Create Date: 2026-12-13
"""
from alembic import op


revision = "0027_mod_auth_codes"
down_revision = "0026_worldmap_delta_gc"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE users.mod_auth_codes (
            code TEXT PRIMARY KEY,
            account_id INTEGER NOT NULL REFERENCES users.web_accounts(id) ON DELETE CASCADE,
            active_uuid UUID NULL,
            mod_id VARCHAR(64) NOT NULL DEFAULT 'voxelmap',
            expires_at TIMESTAMPTZ NOT NULL,
            used_at TIMESTAMPTZ NULL,
            issued_ip VARCHAR(64) NULL,
            exchanged_ip VARCHAR(64) NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_mod_auth_codes_account_active
            ON users.mod_auth_codes (account_id, mod_id)
            WHERE used_at IS NULL;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS users.mod_auth_codes;")
