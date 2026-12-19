"""Add destination field profiles and payload preview persistence.

Revision ID: 20261219_0005
Revises: 20261219_0004
"""
from alembic import op

from app.models import (
    DestinationMappingRule,
    DestinationMappingRuleAudit,
    WorkspaceSyncPayloadPreview,
)

revision = "20261219_0005"
down_revision = "20261219_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    DestinationMappingRule.__table__.create(bind=bind, checkfirst=True)
    DestinationMappingRuleAudit.__table__.create(bind=bind, checkfirst=True)
    WorkspaceSyncPayloadPreview.__table__.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    # Retain destination profiles and preview audit history on rollback.
    pass