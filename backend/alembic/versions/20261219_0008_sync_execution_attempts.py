"""Add controlled synchronization execution-attempt ledger.

Revision ID: 20261219_0008
Revises: 20261219_0007
"""
from alembic import op

from app.models import WorkspaceSyncExecutionAttempt

revision = "20261219_0008"
down_revision = "20261219_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    WorkspaceSyncExecutionAttempt.__table__.create(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    # Preserve execution-attempt audit history on rollback.
    pass
