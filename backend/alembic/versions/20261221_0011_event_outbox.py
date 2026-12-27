"""Add a transactional outbox for reliable event publication.

Revision ID: 20261221_0011
Revises: 20261220_0010
"""
from alembic import op

from app.models import IntegrationEventOutbox

revision = "20261221_0011"
down_revision = "20261220_0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    IntegrationEventOutbox.__table__.create(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    op.drop_table(IntegrationEventOutbox.__tablename__)