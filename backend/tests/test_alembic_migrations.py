from alembic import command
from alembic.config import Config
from pathlib import Path
from sqlalchemy import create_engine, inspect, text

from app.models import IntegrationAccount


def test_bootstrap_migration_preserves_existing_data_and_creates_workspace_tables(tmp_path, monkeypatch):
    # This migration test owns its SQLite URL; do not let deployment DATABASE_URL override it.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    database_file = tmp_path / "synccore_migration_test.db"
    sync_url = f"sqlite:///{database_file.as_posix()}"
    async_url = f"sqlite+aiosqlite:///{database_file.as_posix()}"

    # Simulate an existing installation with legacy records already present.
    engine = create_engine(sync_url)
    IntegrationAccount.__table__.create(engine)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO integration_accounts "
            "(id, provider, external_account_id, status, metadata, created_at, updated_at) "
            "VALUES ('00000000-0000-0000-0000-000000000001', 'generic_rest', 'legacy-store', 'connected', '{}', '2026-12-16 00:00:00', '2026-12-16 00:00:00')"
        ))
    engine.dispose()

    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", async_url)
    command.upgrade(config, "head")

    verify_engine = create_engine(sync_url)
    tables = set(inspect(verify_engine).get_table_names())
    assert {
        "integration_accounts",
        "workspaces",
        "workspace_members",
        "integration_connections",
        "semantic_concepts",
        "semantic_schema_snapshots",
        "semantic_mapping_rules",
        "semantic_mapping_approval_audit",
        "integration_credential_audit",
        "workspace_sync_runs",
        "workspace_sync_events",
        "destination_mapping_rules",
        "destination_mapping_rule_audit",
        "workspace_sync_payload_previews",
        "workspace_sync_operations",
        "workspace_sync_execution_authorizations",
        "workspace_sync_execution_authorization_audit",
        "workspace_sync_execution_attempts",
        "workspace_sync_execution_target_locks",
        "integration_event_outbox",
        "workspace_event_sync_routes",
        "workspace_event_sync_triggers",
        "universal_destination_payload_previews",
    }.issubset(tables)
    with verify_engine.connect() as connection:
        row = connection.execute(text(
            "SELECT external_account_id, status FROM integration_accounts "
            "WHERE id = '00000000-0000-0000-0000-000000000001'"
        )).one()
        assert row == ("legacy-store", "connected")
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        assert version == "20261224_0016"
        event_columns = {column["name"] for column in inspect(verify_engine).get_columns("integration_events")}
        outbox_columns = {column["name"] for column in inspect(verify_engine).get_columns("integration_event_outbox")}
        assert {"workspace_id", "connection_id", "provider", "entity_type", "idempotency_key", "trace_id"}.issubset(event_columns)
        assert {"workspace_id", "connection_id", "provider", "entity_type", "idempotency_key"}.issubset(outbox_columns)
        operation_columns = {column["name"] for column in inspect(verify_engine).get_columns("workspace_sync_operations")}
        authorization_columns = {column["name"] for column in inspect(verify_engine).get_columns("workspace_sync_execution_authorizations")}
        assert "target_provider_version" in operation_columns
        assert "target_provider_version" in authorization_columns
        assert "target_schema_hash" in authorization_columns
        assert "write_capability_hash" in authorization_columns
        route_columns = {column["name"] for column in inspect(verify_engine).get_columns("workspace_event_sync_routes")}
        trigger_columns = {column["name"] for column in inspect(verify_engine).get_columns("workspace_event_sync_triggers")}
        assert {"workspace_id", "source_connection_id", "target_connection_id", "entity_type", "enabled", "mode"}.issubset(route_columns)
        assert {"workspace_id", "integration_event_id", "route_id", "sync_run_id", "status", "attempts"}.issubset(trigger_columns)
    verify_engine.dispose()