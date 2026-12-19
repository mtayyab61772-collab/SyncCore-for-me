"""Add two-person workspace sync execution approval ledger.

Revision ID: 20261219_0007
Revises: 20261219_0006
"""
from alembic import op

from app.models import (
    WorkspaceSyncExecutionAuthorization,
    WorkspaceSyncExecutionAuthorizationAudit,
)

revision = "20261219_0007"
down_revision = "20261219_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    WorkspaceSyncExecutionAuthorization.__table__.create(bind=bind, checkfirst=True)
    WorkspaceSyncExecutionAuthorizationAudit.__table__.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    # Preserve approval history on rollback.
    pass
