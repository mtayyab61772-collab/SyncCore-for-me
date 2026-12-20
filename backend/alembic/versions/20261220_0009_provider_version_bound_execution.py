"""Bind provider version into workspace sync execution approvals.

Revision ID: 20261220_0009
Revises: 20261219_0008
"""
from alembic import op
import sqlalchemy as sa

revision = "20261220_0009"
down_revision = "20261219_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    operation_columns = {column["name"] for column in inspector.get_columns("workspace_sync_operations")}
    authorization_columns = {column["name"] for column in inspector.get_columns("workspace_sync_execution_authorizations")}

    if "target_provider_version" not in operation_columns:
        op.add_column(
            "workspace_sync_operations",
            sa.Column("target_provider_version", sa.String(length=100), nullable=True),
        )
    if "target_provider_version" not in authorization_columns:
        op.add_column(
            "workspace_sync_execution_authorizations",
            sa.Column("target_provider_version", sa.String(length=100), nullable=True),
        )


def downgrade() -> None:
    # Keep historic approval snapshots intact on rollback.
    pass