"""Add metadata-only credential lifecycle audit records.

Revision ID: 20261217_0003
Revises: 20261217_0002
"""
from alembic import op

from app.models import IntegrationCredentialAudit

revision = "20261217_0003"
down_revision = "20261217_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    IntegrationCredentialAudit.__table__.create(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    # Preserve operational audit history on rollback.
    pass
