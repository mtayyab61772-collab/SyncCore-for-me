"""Add transaction-scoped workspace target execution locks.

Revision ID: 20261220_0010
Revises: 20261220_0009
"""
from alembic import op

from app.models import WorkspaceSyncExecutionTargetLock

revision = "20261220_0010"
down_revision = "20261220_0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    WorkspaceSyncExecutionTargetLock.__table__.create(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    # Preserve lock-key rows for audit/recovery; the table is safe to retain.
    pass