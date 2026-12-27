import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Base, IntegrationConnection, Workspace


def test_workspace_and_connection_tables_are_additive_and_createable():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    tables = set(inspect(engine).get_table_names())
    assert {
        "workspaces",
        "workspace_members",
        "integration_connections",
        "integration_accounts",
        "sync_runs",
        "sync_events",
        "workspace_sync_runs",
        "workspace_sync_events",
        "destination_mapping_rules",
        "destination_mapping_rule_audit",
        "workspace_sync_payload_previews",
    }.issubset(tables)

    connection_columns = {
        column["name"] for column in inspect(engine).get_columns("integration_connections")
    }
    assert {"workspace_id", "provider", "external_account_id", "credential_ref"}.issubset(
        connection_columns
    )


def test_same_external_store_can_be_connected_in_different_workspaces():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        first = Workspace(name="Agency A", slug="agency-a")
        second = Workspace(name="Agency B", slug="agency-b")
        session.add_all([first, second])
        session.flush()

        session.add_all([
            IntegrationConnection(
                workspace_id=first.id,
                provider="generic_rest",
                external_account_id="store-123",
                display_name="Client A store",
                credential_ref="secret://workspace-a/generic_rest/store-123",
            ),
            IntegrationConnection(
                workspace_id=second.id,
                provider="generic_rest",
                external_account_id="store-123",
                display_name="Client B store",
                credential_ref="secret://workspace-b/generic_rest/store-123",
            ),
        ])
        session.commit()

        assert session.query(IntegrationConnection).count() == 2


def test_duplicate_provider_account_is_rejected_inside_same_workspace():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        workspace = Workspace(name="NEXAFAB", slug="nexafab")
        session.add(workspace)
        session.flush()

        session.add(IntegrationConnection(
            workspace_id=workspace.id,
            provider="generic_rest",
            external_account_id="store-123",
        ))
        session.commit()

        session.add(IntegrationConnection(
            workspace_id=workspace.id,
            provider="generic_rest",
            external_account_id="store-123",
        ))
        with pytest.raises(IntegrityError):
            session.commit()