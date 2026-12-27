from uuid import uuid4

import pytest

from app.core.connector_contracts import ConnectionCheck, ConnectionContext, ConnectorPage
from app.core.connector_sdk import ConnectorManifest, ConnectorPluginRegistry, ConnectorSDKError
from app.core.destination_write_contracts import (
    DestinationWriteContractError,
    DestinationWriteRequest,
    ProviderReadback,
    ProviderWriteReceipt,
    canonical_payload_hash,
    reconcile_destination_write,
)


PROVIDER = "example_crm"
ENTITY = "contact"
RECORD_ID = "contact-42"
IDEMPOTENCY_KEY = "operation-key-42"
PAYLOAD = {"name": "Updated", "address": {"city": "Lahore"}}


def make_request(**overrides):
    values = {
        "operation_id": "operation-42",
        "workspace_id": uuid4(),
        "connection_id": uuid4(),
        "provider": PROVIDER,
        "entity_type": ENTITY,
        "external_record_id": RECORD_ID,
        "idempotency_key": IDEMPOTENCY_KEY,
        "payload": PAYLOAD,
        "payload_hash": canonical_payload_hash(PAYLOAD),
        "expected_provider_version": "version-17",
        "target_schema_hash": "a" * 64,
        "mapping_profile_hash": "b" * 64,
    }
    values.update(overrides)
    return DestinationWriteRequest(**values)


def make_receipt(**overrides):
    values = {
        "provider": PROVIDER,
        "entity_type": ENTITY,
        "external_record_id": RECORD_ID,
        "idempotency_key": IDEMPOTENCY_KEY,
        "outcome": "accepted",
        "provider_request_id": "request-123",
        "resulting_provider_version": "version-18",
    }
    values.update(overrides)
    return ProviderWriteReceipt(**values)


def make_readback(**overrides):
    values = {
        "provider": PROVIDER,
        "entity_type": ENTITY,
        "external_record_id": RECORD_ID,
        "provider_version": "version-18",
        "fields": {"name": "Updated", "address": {"city": "Lahore"}},
    }
    values.update(overrides)
    return ProviderReadback(**values)


def test_write_request_binds_exact_payload_and_version_precondition():
    original = {"name": "Updated", "address": {"city": "Lahore"}, "tags": ["a", "b"]}
    request = make_request(
        payload=original,
        payload_hash=canonical_payload_hash(original),
    )
    assert request.payload_hash == canonical_payload_hash(original)
    assert request.expected_provider_version == "version-17"
    with pytest.raises(TypeError):
        request.payload["name"] = "Changed"
    with pytest.raises(TypeError):
        request.payload["address"]["city"] = "Karachi"
    with pytest.raises(AttributeError):
        request.payload["tags"].append("c")
    original["address"]["city"] = "Islamabad"
    original["tags"].append("d")
    assert request.payload["address"]["city"] == "Lahore"
    assert request.payload["tags"] == ("a", "b")


def test_write_request_rejects_hash_mismatch_missing_version_and_non_json_values():
    with pytest.raises(DestinationWriteContractError, match="does not match"):
        make_request(payload_hash="c" * 64)
    with pytest.raises(DestinationWriteContractError, match="expected_provider_version"):
        make_request(expected_provider_version="")
    with pytest.raises(DestinationWriteContractError, match="finite"):
        canonical_payload_hash({"amount": float("nan")})


def test_receipt_and_readback_must_be_bound_to_exact_provider_record():
    request = make_request()
    wrong_receipt = make_receipt(external_record_id="another-contact")
    result = reconcile_destination_write(request, wrong_receipt, make_readback())
    assert result.status == "identity_mismatch"
    assert result.reason_code == "PROVIDER_RECEIPT_IDENTITY_MISMATCH"

    wrong_readback = make_readback(external_record_id="another-contact")
    result = reconcile_destination_write(request, make_receipt(), wrong_readback)
    assert result.status == "identity_mismatch"
    assert result.reason_code == "POST_WRITE_READBACK_IDENTITY_MISMATCH"


def test_success_requires_accepted_receipt_and_exact_nested_readback():
    result = reconcile_destination_write(make_request(), make_receipt(), make_readback())
    assert result.status == "verified"
    assert result.reason_code is None
    assert result.mismatched_fields == ()


def test_readback_mismatch_and_missing_readback_never_report_success():
    stale_version = make_readback(provider_version="version-17")
    result = reconcile_destination_write(make_request(), make_receipt(), stale_version)
    assert result.status == "reconciliation_required"
    assert result.reason_code == "POST_WRITE_VERSION_MISMATCH"

    mismatch = make_readback(fields={"name": "Unexpected", "address": {"city": "Lahore"}})
    result = reconcile_destination_write(make_request(), make_receipt(), mismatch)
    assert result.status == "reconciliation_required"
    assert result.reason_code == "POST_WRITE_VALUE_MISMATCH"
    assert result.mismatched_fields == ("name",)

    result = reconcile_destination_write(make_request(), make_receipt(), None)
    assert result.status == "reconciliation_required"
    assert result.reason_code == "POST_WRITE_READBACK_MISSING"


def test_unknown_or_rejected_provider_outcome_never_becomes_success():
    request = make_request()
    readback = make_readback()
    for outcome, reason in (
        ("unknown", "PROVIDER_WRITE_OUTCOME_UNKNOWN"),
        ("rejected", "PROVIDER_WRITE_REJECTED"),
    ):
        result = reconcile_destination_write(
            request, make_receipt(outcome=outcome), readback
        )
        assert result.status == "reconciliation_required"
        assert result.reason_code == reason


class ReadOnlyFakeConnector:
    provider = PROVIDER

    async def verify_connection(self, context):
        return ConnectionCheck(connected=True, message="verified")

    async def fetch(self, entity_type, context, *, cursor=None, limit=100):
        return ConnectorPage(records=(), has_more=False)


class WriteCapableFakeConnector(ReadOnlyFakeConnector):
    async def apply_destination_write(self, request, context):
        return make_receipt()

    async def read_back_destination_record(self, request, context):
        return make_readback()


def make_manifest(**overrides):
    values = {
        "provider": PROVIDER,
        "display_name": "Example CRM",
        "category": "crm",
        "version": "1.0.0",
        "entities": ("contact",),
        "auth_methods": ("oauth2",),
        "capabilities": (
            "read", "write", "idempotent_write", "source_version",
            "optimistic_concurrency",
        ),
        "multi_account_safe": True,
    }
    values.update(overrides)
    return ConnectorManifest(**values)


def make_context():
    return ConnectionContext(
        connection_id=uuid4(),
        workspace_id=uuid4(),
        provider=PROVIDER,
        external_account_id="account-1",
        configuration={},
        credential_ref="secret://reference",
    )


def test_write_manifest_requires_idempotency_version_and_concurrency_guarantees():
    with pytest.raises(ConnectorSDKError, match="idempotent_write, source_version"):
        make_manifest(capabilities=("read", "write"))
    with pytest.raises(ConnectorSDKError, match="optimistic_concurrency"):
        make_manifest(capabilities=(
            "read", "write", "idempotent_write", "source_version"
        ))


def test_plugin_registry_rejects_write_manifest_with_read_only_adapter():
    registry = ConnectorPluginRegistry()
    registry.register(make_manifest(), lambda context, credentials: ReadOnlyFakeConnector())
    with pytest.raises(ConnectorSDKError, match="apply_destination_write"):
        registry.create(PROVIDER, make_context(), {})


def test_plugin_registry_accepts_adapter_implementing_destination_write_contract():
    registry = ConnectorPluginRegistry()
    registry.register(make_manifest(), lambda context, credentials: WriteCapableFakeConnector())
    connector = registry.create(PROVIDER, make_context(), {})
    assert connector.provider == PROVIDER