from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.core.connector_contracts import (
    ConnectionCheck,
    ConnectionContext,
    ConnectorEventEnvelope,
    ConnectorPage,
)
from app.core.connector_sdk import (
    ConnectorManifest,
    ConnectorPluginRegistry,
    ConnectorSDKError,
)


class FakeConnector:
    provider = "example_crm"

    async def verify_connection(self, context):
        return ConnectionCheck(connected=True, message="verified")

    async def fetch(self, entity_type, context, *, cursor=None, limit=100):
        return ConnectorPage(records=({"id": "record-1"},), has_more=False)


def _manifest(**overrides):
    values = {
        "provider": "example_crm",
        "display_name": "Example CRM",
        "category": "crm",
        "version": "1.0.0",
        "entities": ("contact", "company"),
        "auth_methods": ("oauth2",),
        "capabilities": ("read", "schema_discovery", "webhook_ingestion"),
        "multi_account_safe": True,
    }
    values.update(overrides)
    return ConnectorManifest(**values)


def _context(provider="example_crm"):
    return ConnectionContext(
        connection_id=uuid4(),
        workspace_id=uuid4(),
        provider=provider,
        external_account_id="account-1",
        configuration={"region": "eu"},
        credential_ref="secret://opaque-reference",
    )


def test_manifest_requires_semver_and_supported_capabilities():
    with pytest.raises(ConnectorSDKError, match="semantic versioning"):
        _manifest(version="1.0")

    with pytest.raises(ConnectorSDKError, match="Unsupported connector capability"):
        _manifest(capabilities=("read", "run_arbitrary_code"))

    with pytest.raises(ConnectorSDKError, match="must also declare read"):
        _manifest(capabilities=("write",))


def test_plugin_registry_registers_and_lists_approved_plugins():
    registry = ConnectorPluginRegistry()
    registry.register(_manifest(), lambda context, credentials: FakeConnector())

    manifest = registry.get_manifest("EXAMPLE_CRM")
    assert manifest.provider == "example_crm"
    assert [item.provider for item in registry.list_manifests()] == ["example_crm"]

    with pytest.raises(ConnectorSDKError, match="already registered"):
        registry.register(_manifest(), lambda context, credentials: FakeConnector())


def test_plugin_factory_receives_immutable_workspace_credentials():
    registry = ConnectorPluginRegistry()
    received = {}

    def factory(context, credentials):
        received["context"] = context
        received["credentials"] = credentials
        return FakeConnector()

    registry.register(_manifest(), factory)
    credentials = {"access_token": "secret-value"}
    connector = registry.create("example_crm", _context(), credentials)

    assert connector.provider == "example_crm"
    assert received["context"].credential_ref == "secret://opaque-reference"
    assert received["credentials"]["access_token"] == "secret-value"
    with pytest.raises(TypeError):
        received["credentials"]["access_token"] = "changed"
    assert credentials["access_token"] == "secret-value"


def test_plugin_registry_rejects_context_provider_mismatch():
    registry = ConnectorPluginRegistry()
    registry.register(_manifest(), lambda context, credentials: FakeConnector())

    with pytest.raises(ConnectorSDKError, match="does not match"):
        registry.create("example_crm", _context("another_crm"), {})


def test_plugin_registry_rejects_connectors_not_implementing_shared_contract():
    registry = ConnectorPluginRegistry()
    registry.register(_manifest(), lambda context, credentials: object())

    with pytest.raises(ConnectorSDKError, match="does not implement"):
        registry.create("example_crm", _context(), {})


def test_plugin_registry_rejects_not_multi_account_safe_plugins():
    registry = ConnectorPluginRegistry()
    registry.register(
        _manifest(multi_account_safe=False),
        lambda context, credentials: FakeConnector(),
    )

    with pytest.raises(ConnectorSDKError, match="not been approved"):
        registry.create("example_crm", _context(), {})


def test_connector_event_envelope_is_provider_neutral_and_serializable():
    workspace_id = uuid4()
    connection_id = uuid4()
    event = ConnectorEventEnvelope(
        event_id="provider-event-42",
        workspace_id=workspace_id,
        connection_id=connection_id,
        provider="example_crm",
        entity_type="contact",
        external_record_id="contact-7",
        event_type="contact.updated",
        source_version="v18",
        schema_version="3",
        occurred_at=datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc),
        payload={"email": "person@example.com", "extensions": {"tier": "gold"}},
        trace_id="trace-abc",
    )

    serialized = event.to_dict()
    assert serialized["provider"] == "example_crm"
    assert serialized["entity_type"] == "contact"
    assert serialized["workspace_id"] == str(workspace_id)
    assert serialized["connection_id"] == str(connection_id)
    assert serialized["payload"]["extensions"]["tier"] == "gold"
    assert len(serialized["idempotency_key"]) == 64
    assert event.idempotency_key == serialized["idempotency_key"]


def test_event_envelope_idempotency_is_workspace_and_event_scoped():
    values = {
        "event_id": "event-1",
        "workspace_id": uuid4(),
        "connection_id": uuid4(),
        "provider": "example_crm",
        "entity_type": "contact",
        "external_record_id": "contact-1",
        "event_type": "contact.updated",
        "payload": {"email": "a@example.com"},
    }
    first = ConnectorEventEnvelope(**values)
    repeated = ConnectorEventEnvelope(**values)
    other_workspace = ConnectorEventEnvelope(**{**values, "workspace_id": uuid4()})

    assert first.idempotency_key == repeated.idempotency_key
    assert first.idempotency_key != other_workspace.idempotency_key


def test_event_envelope_rejects_naive_timestamps_and_non_json_payloads():
    values = {
        "event_id": "event-1",
        "workspace_id": uuid4(),
        "connection_id": uuid4(),
        "provider": "example_crm",
        "entity_type": "contact",
        "external_record_id": "contact-1",
        "event_type": "contact.updated",
        "payload": {"created": object()},
    }
    with pytest.raises(ValueError, match="JSON-compatible"):
        ConnectorEventEnvelope(**values)

    values["payload"] = {"email": "a@example.com"}
    values["received_at"] = datetime(2026, 12, 20, 10, 0)
    with pytest.raises(ValueError, match="timezone-aware"):
        ConnectorEventEnvelope(**values)