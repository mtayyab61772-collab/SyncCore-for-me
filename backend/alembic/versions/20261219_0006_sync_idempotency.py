
"""Add workspace sync idempotency and conflict ledger.

Revision ID: 20261219_0006
Revises: 20261219_0005
"""
from alembic import op

from app.models import WorkspaceSyncOperation

revision = "20261219_0006"
down_revision = "20261219_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    WorkspaceSyncOperation.__table__.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    # Preserve the operation/idempotency audit ledger on rollback.
    pass
