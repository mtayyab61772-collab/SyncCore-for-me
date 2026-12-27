"""Bootstrap the current SyncCore schema without dropping existing data.

Revision ID: 20261216_0001
Revises:
Create Date: 2026-12-16
"""
from alembic import op

from app.models import Base

revision = "20261216_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Create only missing tables/indexes; existing rows and tables are untouched.
    Base.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    # Intentionally non-destructive. Data removal requires a reviewed migration.
    pass