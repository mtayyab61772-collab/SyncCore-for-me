[Reading 24 lines from start (total: 24 lines, 0 remaining)]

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

[executed on device: DESKTOP-4C8LBMF (268e89c4-fa17-4b03-959e-10daa79d4576)]