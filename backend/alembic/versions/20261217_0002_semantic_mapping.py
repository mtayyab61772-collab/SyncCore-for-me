"""Persist semantic concepts, discovered schemas and approved mapping rules.

Revision ID: 20261217_0002
Revises: 20261216_0001
"""
from alembic import op

from app.models import (
    SemanticConceptRecord,
    SemanticMappingApprovalAudit,
    SemanticMappingRuleRecord,
    SemanticSchemaSnapshot,
)

revision = "20261217_0002"
down_revision = "20261216_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    for model in (
        SemanticConceptRecord,
        SemanticSchemaSnapshot,
        SemanticMappingRuleRecord,
        SemanticMappingApprovalAudit,
    ):
        model.__table__.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    # Keep customer mapping and approval records; rollback is intentionally non-destructive.
    pass