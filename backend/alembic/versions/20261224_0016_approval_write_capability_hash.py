"""Bind approvals to the provider/entity write capability policy.

Revision ID: 20261224_0016
Revises: 20261224_0015
"""
from alembic import op
import sqlalchemy as sa

revision = "20261224_0016"
down_revision = "20261224_0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns(
            "workspace_sync_execution_authorizations"
        )
    }
    if "write_capability_hash" not in columns:
        op.add_column(
            "workspace_sync_execution_authorizations",
            sa.Column("write_capability_hash", sa.String(length=64), nullable=True),
        )


def downgrade() -> None:
    columns = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns(
            "workspace_sync_execution_authorizations"
        )
    }
    if "write_capability_hash" in columns:
        op.drop_column("workspace_sync_execution_authorizations", "write_capability_hash")