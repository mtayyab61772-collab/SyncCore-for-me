"""Vendor-neutral connector SDK and runtime plugin registry.

Provider packages implement the small ReadConnector contract and register a
manifest plus factory. SyncCore owns credentials, workspace isolation, policy,
mapping, event delivery and execution authorization; provider plugins only
translate provider-specific APIs to the shared contract.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable, Mapping

from app.core.connector_contracts import ConnectionContext, ReadConnector
from app.core.destination_write_contracts import DestinationWriteConnector


class ConnectorSDKError(ValueError):
    """Safe error raised for invalid manifests or plugin registrations."""


@dataclass(frozen=True, slots=True)
class ConnectorManifest:
    provider: str
    display_name: str
    category: str
    version: str
    entities: tuple[str, ...]
    auth_methods: tuple[str, ...]
    capabilities: tuple[str, ...]
    multi_account_safe: bool = True
    documentation_url: str | None = None

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,59}", self.provider):
            raise ConnectorSDKError("Provider must be a normalized connector key.")
        if not self.display_name.strip() or not self.category.strip():
            raise ConnectorSDKError("Connector display name and category are required.")
        if not re.fullmatch(r"\d+\.\d+\.\d+", self.version):
            raise ConnectorSDKError("Connector version must use semantic versioning (MAJOR.MINOR.PATCH).")
        for field_name, values in (
            ("entities", self.entities),
            ("auth_methods", self.auth_methods),
            ("capabilities", self.capabilities),
        ):
            cleaned = tuple(value.strip().lower() for value in values)
            if any(not value for value in cleaned) or len(set(cleaned)) != len(cleaned):
                raise ConnectorSDKError(f"Connector {field_name} must be non-empty and unique.")
            if cleaned != values:
                raise ConnectorSDKError(f"Connector {field_name} values must be normalized lowercase keys.")
        allowed = {
            "read", "schema_discovery", "webhook_ingestion", "polling",
            "write", "bulk_read", "idempotent_write", "source_version",
            "optimistic_concurrency",
        }
        unknown = set(self.capabilities) - allowed
        if unknown:
            raise ConnectorSDKError(
                "Unsupported connector capability: " + ", ".join(sorted(unknown))
            )
        if "write" in self.capabilities and "read" not in self.capabilities:
            raise ConnectorSDKError("A write-capable connector must also declare read capability.")
        if "write" in self.capabilities:
            required_write_guarantees = {
                "idempotent_write", "source_version", "optimistic_concurrency"
            }
            missing = required_write_guarantees - set(self.capabilities)
            if missing:
                raise ConnectorSDKError(
                    "A write-capable connector must declare idempotent_write, source_version, and optimistic_concurrency."
                )


@dataclass(frozen=True, slots=True)
class ConnectorRegistration:
    manifest: ConnectorManifest
    factory: Callable[[ConnectionContext, Mapping[str, str]], ReadConnector]


class ConnectorPluginRegistry:
    """Explicit, deterministic registry for trusted first-party/installed plugins.

    Plugins are not imported from arbitrary user input. The application registers
    approved factories at startup, then creates an isolated adapter per connection.
    """

    def __init__(self) -> None:
        self._registrations: dict[str, ConnectorRegistration] = {}

    def register(
        self,
        manifest: ConnectorManifest,
        factory: Callable[[ConnectionContext, Mapping[str, str]], ReadConnector],
    ) -> None:
        key = manifest.provider
        if key in self._registrations:
            raise ConnectorSDKError(f"Connector plugin is already registered: {key}")
        if not callable(factory):
            raise ConnectorSDKError("Connector plugin factory must be callable.")
        self._registrations[key] = ConnectorRegistration(manifest=manifest, factory=factory)

    def get_manifest(self, provider: str) -> ConnectorManifest:
        key = provider.strip().lower()
        try:
            return self._registrations[key].manifest
        except KeyError:
            raise ConnectorSDKError(f"No installed connector plugin for provider '{key}'.") from None

    def list_manifests(self) -> tuple[ConnectorManifest, ...]:
        return tuple(
            registration.manifest
            for _, registration in sorted(self._registrations.items())
        )

    def create(
        self,
        provider: str,
        context: ConnectionContext,
        credentials: Mapping[str, str],
    ) -> ReadConnector:
        key = provider.strip().lower()
        if context.provider != key:
            raise ConnectorSDKError("Connection context provider does not match the requested plugin.")
        try:
            registration = self._registrations[key]
        except KeyError:
            raise ConnectorSDKError(f"No installed connector plugin for provider '{key}'.") from None

        if not registration.manifest.multi_account_safe:
            raise ConnectorSDKError("This connector has not been approved for workspace-isolated accounts.")

        # The immutable copy prevents a provider plugin from mutating the
        # credential mapping shared with request-level application code.
        connector = registration.factory(context, MappingProxyType(dict(credentials)))
        if not isinstance(connector, ReadConnector):
            raise ConnectorSDKError(
                f"Connector plugin '{key}' does not implement verify_connection and fetch."
            )
        if connector.provider.strip().lower() != key:
            raise ConnectorSDKError("Connector factory returned an adapter for a different provider.")
        if (
            "write" in registration.manifest.capabilities
            and not isinstance(connector, DestinationWriteConnector)
        ):
            raise ConnectorSDKError(
                "A write-capable connector must implement apply_destination_write and read_back_destination_record."
            )
        return connector