"""Add durable universal destination payload preview history.

Revision ID: 20261224_0014
Revises: 20261221_0013
"""
from alembic import op
import sqlalchemy as sa

revision = "20261224_0014"
down_revision = "20261221_0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "universal_destination_payload_previews" not in tables:
        op.create_table(
            "universal_destination_payload_previews",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
            sa.Column(
                "workspace_id", sa.Uuid(as_uuid=True),
                sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False,
            ),
            sa.Column("provider", sa.String(60), nullable=False),
            sa.Column("entity_type", sa.String(40), nullable=False),
            sa.Column("canonical_schema_version", sa.String(40), nullable=False),
            sa.Column("target_contract_id", sa.String(120), nullable=False),
            sa.Column("target_contract_version", sa.String(40), nullable=False),
            sa.Column("target_schema_hash", sa.String(64), nullable=False),
            sa.Column("preview_hash", sa.String(64), nullable=False),
            sa.Column("status", sa.String(30), nullable=False),
            sa.Column("rule_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("applied_rule_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("preview", sa.JSON(), nullable=False),
            sa.Column("created_by", sa.String(255), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )

    indexes = {item["name"] for item in sa.inspect(bind).get_indexes("universal_destination_payload_previews")}
    for name, columns in (
        ("ix_universal_destination_payload_previews_workspace_id", ["workspace_id"]),
        ("ix_universal_destination_payload_previews_provider", ["provider"]),
        ("ix_universal_destination_payload_previews_entity_type", ["entity_type"]),
        ("ix_universal_destination_payload_previews_target_schema_hash", ["target_schema_hash"]),
        ("ix_universal_destination_payload_previews_preview_hash", ["preview_hash"]),
        ("ix_universal_destination_payload_previews_status", ["status"]),
        ("ix_universal_preview_workspace_created", ["workspace_id", "created_at"]),
        ("ix_universal_preview_workspace_provider_entity", ["workspace_id", "provider", "entity_type", "created_at"]),
        ("ix_universal_preview_hash", ["preview_hash"]),
    ):
        if name not in indexes:
            op.create_index(name, "universal_destination_payload_previews", columns)


def downgrade() -> None:
    bind = op.get_bind()
    if "universal_destination_payload_previews" in set(sa.inspect(bind).get_table_names()):
        op.drop_table("universal_destination_payload_previews")