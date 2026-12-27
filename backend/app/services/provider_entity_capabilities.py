"""Single source of truth for read-only workspace sync planning capabilities.

These are connector read paths available to bounded sync planning. They do
not imply provider write support, a complete API implementation for all
provider fields, or live tenant qualification.
"""

from dataclasses import dataclass
import hashlib
import json


UNIVERSAL_SYNC_READ_MAP: dict[str, dict[str, str]] = {
    "woocommerce": {"product": "product", "sales_order": "order"},
    "erpnext": {
        key: key for key in (
            "product", "contact", "company", "customer", "supplier", "address",
            "location", "warehouse", "inventory_balance", "sales_order",
            "purchase_order", "shipment", "invoice", "payment", "employee",
        )
    },
    "hubspot": {"contact": "contact", "company": "company"},
    "salesforce": {"contact": "contact", "company": "company"},
}


def supports_sync_read(provider: str, entity_type: str) -> bool:
    """Return whether one workspace connector exposes a planning read path."""
    return entity_type in UNIVERSAL_SYNC_READ_MAP.get(provider, {})


def common_sync_entities(source_provider: str, target_provider: str) -> tuple[str, ...]:
    """Return sorted canonical entities readable by both selected providers."""
    source = set(UNIVERSAL_SYNC_READ_MAP.get(source_provider, {}))
    target = set(UNIVERSAL_SYNC_READ_MAP.get(target_provider, {}))
    return tuple(sorted(source.intersection(target)))



@dataclass(frozen=True, slots=True)
class DestinationWriteCapability:
    """Explicit provider/entity admission state; adapter presence alone is insufficient."""

    provider: str
    entity_type: str
    adapter_available: bool = False
    schema_verified: bool = False
    tenant_qualified: bool = False
    concurrency_guard_verified: bool = False
    execution_enabled: bool = False
    policy_version: str = "write-admission-v2-atomic-concurrency"

    @property
    def policy_hash(self) -> str:
        payload = {
            "provider": self.provider,
            "entity_type": self.entity_type,
            "adapter_available": self.adapter_available,
            "schema_verified": self.schema_verified,
            "tenant_qualified": self.tenant_qualified,
            "concurrency_guard_verified": self.concurrency_guard_verified,
            "execution_enabled": self.execution_enabled,
            "policy_version": self.policy_version,
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @property
    def admitted(self) -> bool:
        return all((
            self.adapter_available,
            self.schema_verified,
            self.tenant_qualified,
            self.concurrency_guard_verified,
            self.execution_enabled,
        ))

    @property
    def block_reason(self) -> str | None:
        if not self.adapter_available:
            return "PROVIDER_WRITE_ADAPTER_UNAVAILABLE"
        if not self.schema_verified:
            return "PROVIDER_SCHEMA_NOT_VERIFIED"
        if not self.tenant_qualified:
            return "PROVIDER_TENANT_NOT_QUALIFIED"
        if not self.concurrency_guard_verified:
            return "PROVIDER_ATOMIC_CONCURRENCY_NOT_VERIFIED"
        if not self.execution_enabled:
            return "PROVIDER_WRITE_CAPABILITY_DISABLED"
        return None




# Destination adapters are registered only after provider-neutral qualification.
_DESTINATION_WRITE_CAPABILITIES: dict[tuple[str, str], DestinationWriteCapability] = {}


def destination_write_capability(
    provider: str, entity_type: str
) -> DestinationWriteCapability:
    """Return fail-closed write admission for one normalized provider/entity pair."""
    key = (str(provider).strip().lower(), str(entity_type).strip().lower())
    return _DESTINATION_WRITE_CAPABILITIES.get(
        key,
        DestinationWriteCapability(provider=key[0], entity_type=key[1]),
    )


def supports_destination_write(provider: str, entity_type: str) -> bool:
    """True only after adapter, provider schema, tenant and operator gates all pass."""
    return destination_write_capability(provider, entity_type).admitted