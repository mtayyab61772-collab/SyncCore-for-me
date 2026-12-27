from uuid import uuid4

import pytest

from app.core.connector_contracts import (
    ConnectionCheck,
    ConnectionContext,
    ConnectorPage,
)
from app.core.connector_sdk import ConnectorManifest, ConnectorPluginRegistry
from app.services import workspace_connectors
from app.services.workspace_connectors import (
    WorkspaceConnectorError,
    build_workspace_destination_connector,
)


class FakeDestinationWriter:
    provider = "example_crm"

    def __init__(self, context):
        self.context = context

    async def verify_connection(self, context):
        return ConnectionCheck(connected=True, message="verified")

    async def fetch(self, entity_type, context, *, cursor=None, limit=100):
        return ConnectorPage(records=(), has_more=False)

    async def apply_destination_write(self, request, context):
        raise AssertionError("Tests must not dispatch provider writes.")

    async def read_back_destination_record(self, request, context):
        raise AssertionError("Tests must not dispatch provider reads.")


def _manifest():
    return ConnectorManifest(
        provider="example_crm",
        display_name="Example CRM",
        category="crm",
        version="1.0.0",
        entities=("contact",),
        auth_methods=("oauth2",),
        capabilities=(
            "read",
            "schema_discovery",
            "write",
            "idempotent_write",
            "source_version",
            "optimistic_concurrency",
        ),
        multi_account_safe=True,
    )


def _connection(provider="example_crm"):
    from app.models import IntegrationConnection

    return IntegrationConnection(
        id=uuid4(),
        workspace_id=uuid4(),
        provider=provider,
        external_account_id="tenant-1",
        configuration_json={},
        credential_ref="secret://opaque",
    )


def test_read_only_workspace_provider_cannot_be_resolved_as_writer():
    from app.config import Settings

    connection = _connection(provider="example_ecommerce")
    settings = Settings(generic_rest_allowed_hosts_csv="")
    with pytest.raises(WorkspaceConnectorError, match="No qualified destination writer"):
        build_workspace_destination_connector(connection, {}, entity_type="product", settings=settings)


def test_workspace_destination_writer_requires_and_preserves_exact_context(monkeypatch):
    connection = _connection()
    registry = ConnectorPluginRegistry()
    registry.register(
        _manifest(),
        lambda context, credentials: FakeDestinationWriter(context),
    )
    monkeypatch.setattr(
        workspace_connectors,
        "get_workspace_connector_registry",
        lambda settings=None: registry,
    )

    writer = build_workspace_destination_connector(
        connection,
        {"access_token": "test-only"},
        entity_type="contact",
    )

    assert writer.provider == connection.provider
    assert writer.context.connection_id == connection.id
    assert writer.context.workspace_id == connection.workspace_id
    assert writer.context.external_account_id == connection.external_account_id


def test_workspace_destination_writer_rejects_cross_connection_context(monkeypatch):
    connection = _connection()
    registry = ConnectorPluginRegistry()

    def wrong_tenant_factory(context, credentials):
        foreign_context = ConnectionContext(
            connection_id=uuid4(),
            workspace_id=context.workspace_id,
            provider=context.provider,
            external_account_id=context.external_account_id,
            configuration=context.configuration,
            credential_ref=context.credential_ref,
        )
        return FakeDestinationWriter(foreign_context)

    registry.register(_manifest(), wrong_tenant_factory)
    monkeypatch.setattr(
        workspace_connectors,
        "get_workspace_connector_registry",
        lambda settings=None: registry,
    )

    with pytest.raises(WorkspaceConnectorError, match="not bound to the selected workspace"):
        build_workspace_destination_connector(connection, {}, entity_type="contact")

def test_workspace_destination_writer_rejects_entity_not_declared_by_manifest(monkeypatch):
    connection = _connection()
    registry = ConnectorPluginRegistry()
    registry.register(
        _manifest(),
        lambda context, credentials: FakeDestinationWriter(context),
    )
    monkeypatch.setattr(
        workspace_connectors,
        "get_workspace_connector_registry",
        lambda settings=None: registry,
    )

    with pytest.raises(WorkspaceConnectorError, match="provider/entity"):
        build_workspace_destination_connector(connection, {}, entity_type="company")
