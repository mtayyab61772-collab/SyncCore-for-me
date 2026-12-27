"""Add explicit workspace event-to-sync preview routes and triggers.

Revision ID: 20261221_0013
Revises: 20261221_0012
"""
from alembic import op
import sqlalchemy as sa

revision = "20261221_0013"
down_revision = "20261221_0012"
branch_labels = None
depends_on = None


def _tables(bind):
    return set(sa.inspect(bind).get_table_names())


def _indexes(bind, table):
    return {item["name"] for item in sa.inspect(bind).get_indexes(table)}


def _create_index_if_missing(bind, name, table, columns):
    if name not in _indexes(bind, table):
        op.create_index(name, table, columns)


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    # The original bootstrap revision uses the current Base.metadata. On a
    # fresh database these tables may already exist before this revision runs.
    # Existing Phase 5.12 installations do not have them and get the DDL below.
    if "workspace_event_sync_routes" not in tables:
        op.create_table(
            "workspace_event_sync_routes",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
            sa.Column("workspace_id", sa.Uuid(as_uuid=True), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("source_connection_id", sa.Uuid(as_uuid=True), sa.ForeignKey("integration_connections.id", ondelete="CASCADE"), nullable=False),
            sa.Column("target_connection_id", sa.Uuid(as_uuid=True), sa.ForeignKey("integration_connections.id", ondelete="CASCADE"), nullable=False),
            sa.Column("entity_type", sa.String(40), nullable=False, server_default="product"),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("mode", sa.String(20), nullable=False, server_default="preview_only"),
            sa.Column("created_by", sa.String(255), nullable=False),
            sa.Column("updated_by", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "workspace_id", "source_connection_id", "target_connection_id", "entity_type",
                name="uq_workspace_event_sync_route",
            ),
        )
    for name, columns in (
        ("ix_workspace_event_sync_routes_workspace_id", ["workspace_id"]),
        ("ix_workspace_event_sync_routes_source_connection_id", ["source_connection_id"]),
        ("ix_workspace_event_sync_routes_target_connection_id", ["target_connection_id"]),
        ("ix_workspace_event_sync_routes_enabled", ["enabled"]),
        ("ix_event_sync_route_source_enabled", ["workspace_id", "source_connection_id", "entity_type", "enabled"]),
    ):
        _create_index_if_missing(bind, name, "workspace_event_sync_routes", columns)

    if "workspace_event_sync_triggers" not in _tables(bind):
        op.create_table(
            "workspace_event_sync_triggers",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
            sa.Column("workspace_id", sa.Uuid(as_uuid=True), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("integration_event_id", sa.Uuid(as_uuid=True), sa.ForeignKey("integration_events.id", ondelete="CASCADE"), nullable=False),
            sa.Column("route_id", sa.Uuid(as_uuid=True), sa.ForeignKey("workspace_event_sync_routes.id", ondelete="CASCADE"), nullable=False),
            sa.Column("sync_run_id", sa.Uuid(as_uuid=True), sa.ForeignKey("workspace_sync_runs.id", ondelete="SET NULL"), nullable=True),
            sa.Column("status", sa.String(30), nullable=False, server_default="queued_for_preview"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_error", sa.String(1000), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "integration_event_id", "route_id",
                name="uq_workspace_event_sync_trigger_event_route",
            ),
        )
    for name, columns in (
        ("ix_workspace_event_sync_triggers_workspace_id", ["workspace_id"]),
        ("ix_workspace_event_sync_triggers_integration_event_id", ["integration_event_id"]),
        ("ix_workspace_event_sync_triggers_route_id", ["route_id"]),
        ("ix_workspace_event_sync_triggers_sync_run_id", ["sync_run_id"]),
        ("ix_workspace_event_sync_triggers_status", ["status"]),
        ("ix_event_sync_trigger_workspace_status", ["workspace_id", "status", "created_at"]),
    ):
        _create_index_if_missing(bind, name, "workspace_event_sync_triggers", columns)


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    if "workspace_event_sync_triggers" in tables:
        op.drop_table("workspace_event_sync_triggers")
    if "workspace_event_sync_routes" in _tables(bind):
        op.drop_table("workspace_event_sync_routes")