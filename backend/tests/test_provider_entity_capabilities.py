from types import SimpleNamespace

from app.services.provider_entity_capabilities import (
    DestinationWriteCapability,
    common_sync_entities,
    destination_write_capability,
    supports_destination_write,
)


def test_destination_write_capability_defaults_to_fail_closed():
    capability = destination_write_capability("generic_rest", "product")
    assert capability.adapter_available is False
    assert capability.admitted is False
    assert capability.block_reason == "PROVIDER_WRITE_ADAPTER_UNAVAILABLE"
    assert supports_destination_write("generic_rest", "product") is False


def test_sync_entity_intersection_uses_adapter_declared_entities():
    assert common_sync_entities(
        ("product", "contact", "company"),
        ("product", "sales_order", "company"),
    ) == ("company", "product")


def test_capability_policy_hash_changes_when_admission_state_changes():
    blocked = DestinationWriteCapability(
        provider="example_connector", entity_type="record",
        adapter_available=True, schema_verified=False,
        tenant_qualified=False, execution_enabled=False,
    )
    qualified = DestinationWriteCapability(
        provider="example_connector", entity_type="record",
        adapter_available=True, schema_verified=True,
        tenant_qualified=True, concurrency_guard_verified=True,
        execution_enabled=True,
    )
    assert blocked.policy_hash != qualified.policy_hash
    assert len(blocked.policy_hash) == 64


def test_capability_blocks_without_verified_atomic_concurrency():
    capability = DestinationWriteCapability(
        provider="example_connector", entity_type="record",
        adapter_available=True, schema_verified=True,
        tenant_qualified=True, concurrency_guard_verified=False,
        execution_enabled=True,
    )
    assert capability.admitted is False
    assert capability.block_reason == "PROVIDER_ATOMIC_CONCURRENCY_NOT_VERIFIED"


def test_policy_hash_changes_when_concurrency_evidence_changes():
    common = dict(
        provider="example_connector", entity_type="record",
        adapter_available=True, schema_verified=True,
        tenant_qualified=True, execution_enabled=True,
    )
    blocked = DestinationWriteCapability(**common, concurrency_guard_verified=False)
    qualified = DestinationWriteCapability(**common, concurrency_guard_verified=True)
    assert blocked.policy_hash != qualified.policy_hash
