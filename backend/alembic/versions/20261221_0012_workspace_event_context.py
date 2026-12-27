"""Persist workspace and connection identity on integration events.

Revision ID: 20261221_0012
Revises: 20261221_0011
"""
from alembic import op
import sqlalchemy as sa

revision = "20261221_0012"
down_revision = "20261221_0011"
branch_labels = None
depends_on = None


def _uuid_type():
    return sa.Uuid(as_uuid=True)


def _column_names(bind, table):
    return {item["name"] for item in sa.inspect(bind).get_columns(table)}


def _index_names(bind, table):
    return {item["name"] for item in sa.inspect(bind).get_indexes(table)}


def _unique_names(bind, table):
    return {item["name"] for item in sa.inspect(bind).get_unique_constraints(table)}


def _foreign_key_names(bind, table):
    return {item.get("name") for item in sa.inspect(bind).get_foreign_keys(table)}


def _add_columns_if_missing(bind, table, columns):
    existing = _column_names(bind, table)
    for column in columns:
        if column.name not in existing:
            op.add_column(table, column)


def _add_fk_if_missing(bind, table, name, referred_table, local_column, remote_column):
    # SQLite bootstrap creates metadata FKs but cannot ALTER an existing table
    # to add a separately named constraint. Production PostgreSQL gets explicit FKs.
    if bind.dialect.name == "sqlite":
        return
    if name not in _foreign_key_names(bind, table):
        op.create_foreign_key(
            name, table, referred_table, [local_column], [remote_column], ondelete="SET NULL"
        )


def _add_index_if_missing(bind, table, name, columns, unique=False):
    if name in _index_names(bind, table) or name in _unique_names(bind, table):
        return
    op.create_index(name, table, columns, unique=unique)


def upgrade() -> None:
    bind = op.get_bind()

    # Provider connector keys support up to 60 characters in the SDK.
    if bind.dialect.name == "postgresql":
        op.alter_column(
            "integration_events",
            "source",
            existing_type=sa.String(40),
            type_=sa.String(60),
            existing_nullable=False,
        )

    # All new fields are nullable so existing global integration events remain valid.
    _add_columns_if_missing(bind, "integration_events", [
        sa.Column("workspace_id", _uuid_type(), nullable=True),
        sa.Column("connection_id", _uuid_type(), nullable=True),
        sa.Column("provider", sa.String(60), nullable=True),
        sa.Column("entity_type", sa.String(40), nullable=True),
        sa.Column("external_record_id", sa.String(255), nullable=True),
        sa.Column("source_version", sa.String(255), nullable=True),
        sa.Column("schema_version", sa.String(64), nullable=True),
        sa.Column("idempotency_key", sa.String(64), nullable=True),
        sa.Column("trace_id", sa.String(100), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True),
    ])
    _add_fk_if_missing(bind, "integration_events", "fk_integration_events_workspace",
                       "workspaces", "workspace_id", "id")
    _add_fk_if_missing(bind, "integration_events", "fk_integration_events_connection",
                       "integration_connections", "connection_id", "id")
    _add_index_if_missing(bind, "integration_events", "uq_integration_event_idempotency_key",
                          ["idempotency_key"], unique=True)
    _add_index_if_missing(bind, "integration_events", "ix_integration_event_workspace_connection",
                          ["workspace_id", "connection_id", "received_at"])
    _add_index_if_missing(bind, "integration_events", "ix_integration_events_provider", ["provider"])
    _add_index_if_missing(bind, "integration_events", "ix_integration_events_entity_type", ["entity_type"])
    _add_index_if_missing(bind, "integration_events", "ix_integration_events_trace_id", ["trace_id"])

    _add_columns_if_missing(bind, "integration_event_outbox", [
        sa.Column("workspace_id", _uuid_type(), nullable=True),
        sa.Column("connection_id", _uuid_type(), nullable=True),
        sa.Column("provider", sa.String(60), nullable=True),
        sa.Column("entity_type", sa.String(40), nullable=True),
        sa.Column("idempotency_key", sa.String(64), nullable=True),
    ])
    _add_fk_if_missing(bind, "integration_event_outbox", "fk_event_outbox_workspace",
                       "workspaces", "workspace_id", "id")
    _add_fk_if_missing(bind, "integration_event_outbox", "fk_event_outbox_connection",
                       "integration_connections", "connection_id", "id")
    _add_index_if_missing(bind, "integration_event_outbox", "ix_event_outbox_workspace_id", ["workspace_id"])
    _add_index_if_missing(bind, "integration_event_outbox", "ix_event_outbox_connection_id", ["connection_id"])
    _add_index_if_missing(bind, "integration_event_outbox", "ix_event_outbox_provider", ["provider"])
    _add_index_if_missing(bind, "integration_event_outbox", "ix_event_outbox_entity_type", ["entity_type"])
    _add_index_if_missing(bind, "integration_event_outbox", "ix_event_outbox_idempotency_key", ["idempotency_key"])


def downgrade() -> None:
    # Data-bearing event metadata is intentionally preserved. This downgrade
    # is non-destructive; removing tenant audit context requires a separate,
    # explicitly reviewed archival operation.
    pass