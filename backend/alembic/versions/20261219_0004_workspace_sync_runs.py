"""Add workspace-scoped synchronization run and event ledger.

Revision ID: 20261219_0004
Revises: 20261217_0003
"""
from alembic import op

from app.models import WorkspaceSyncEvent, WorkspaceSyncRun

revision = "20261219_0004"
down_revision = "20261217_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    WorkspaceSyncRun.__table__.create(bind=bind, checkfirst=True)
    WorkspaceSyncEvent.__table__.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    # Preserve operational run/event history; rollback is intentionally non-destructive.
    pass