"""Bind two-person sync approvals to the reviewed target schema fingerprint.

Revision ID: 20261224_0015
Revises: 20261224_0014
"""
from alembic import op
import sqlalchemy as sa

revision = "20261224_0015"
down_revision = "20261224_0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns(
            "workspace_sync_execution_authorizations"
        )
    }
    if "target_schema_hash" not in columns:
        # Nullable to preserve legacy approval history. Null legacy rows are
        # intentionally non-executable and must be re-approved after a fresh
        # schema-aware safety check.
        op.add_column(
            "workspace_sync_execution_authorizations",
            sa.Column("target_schema_hash", sa.String(length=64), nullable=True),
        )


def downgrade() -> None:
    columns = {
        column["name"]
        for column in sa.inspect(op.get_bind()).get_columns(
            "workspace_sync_execution_authorizations"
        )
    }
    if "target_schema_hash" in columns:
        op.drop_column("workspace_sync_execution_authorizations", "target_schema_hash")