
"""Provider-neutral connector capability helpers and write-admission policy."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Iterable


def connection_supports_sync_read(connection, entity_type: str) -> bool:
    """Check the workspace connection's saved SDK capability snapshot."""
    capability_snapshot = connection.capabilities_json or {}
    if not isinstance(capability_snapshot, dict):
        return False

    sdk_capabilities = set(capability_snapshot.get("sdk_capabilities") or [])
    sdk_entities = set(capability_snapshot.get("sdk_entities") or [])

    # Generic REST has a configured entity set per workspace connection.
    if connection.provider == "generic_rest":
        configuration = connection.configuration_json or {}
        configured = configuration.get("entities") if isinstance(configuration, dict) else None
        return (
            "read" in sdk_capabilities
            and isinstance(configured, dict)
            and entity_type in configured
        )

    return "read" in sdk_capabilities and entity_type in sdk_entities


def common_sync_entities(source_entities: Iterable[str], target_entities: Iterable[str]) -> tuple[str, ...]:
    """Return the sorted overlap of two connector-declared entity sets."""
    return tuple(sorted(set(source_entities).intersection(target_entities)))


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


_DESTINATION_WRITE_CAPABILITIES: dict[tuple[str, str], DestinationWriteCapability] = {}


def destination_write_capability(provider: str, entity_type: str) -> DestinationWriteCapability:
    key = (str(provider).strip().lower(), str(entity_type).strip().lower())
    return _DESTINATION_WRITE_CAPABILITIES.get(
        key,
        DestinationWriteCapability(provider=key[0], entity_type=key[1]),
    )


def supports_destination_write(provider: str, entity_type: str) -> bool:
    return destination_write_capability(provider, entity_type).admitted
