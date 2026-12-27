"""Vendor-neutral connector SDK and trusted external plugin loader.

Only administrator-allowlisted, already-installed Python distributions may
expose entry points. Loading a plugin executes trusted package code in-process;
this is an operator deployment boundary, not a sandbox for untrusted code.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points
from types import MappingProxyType
from typing import Callable, Mapping

from app.core.connector_contracts import ConnectionContext, ReadConnector
from app.core.destination_write_contracts import DestinationWriteConnector

ENTRY_POINT_GROUP = "synccore.connectors"
_ALLOWLIST_ITEM = re.compile(
    r"^(?P<provider>[a-z][a-z0-9_]{1,59})=(?P<distribution>[A-Za-z0-9_.-]+)@(?P<version>[A-Za-z0-9_.+-]+)$"
)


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
            raise ConnectorSDKError("Unsupported connector capability: " + ", ".join(sorted(unknown)))
        if "write" in self.capabilities and "read" not in self.capabilities:
            raise ConnectorSDKError("A write-capable connector must also declare read capability.")
        if "write" in self.capabilities:
            required = {"idempotent_write", "source_version", "optimistic_concurrency"}
            if required - set(self.capabilities):
                raise ConnectorSDKError(
                    "A write-capable connector must declare idempotent_write, source_version, and optimistic_concurrency."
                )


@dataclass(frozen=True, slots=True)
class ConnectorPlugin:
    """Object returned by a trusted package's synccore_connector_plugin entry point."""
    manifest: ConnectorManifest
    factory: Callable[[ConnectionContext, Mapping[str, str]], ReadConnector]


@dataclass(frozen=True, slots=True)
class ConnectorRegistration:
    manifest: ConnectorManifest
    factory: Callable[[ConnectionContext, Mapping[str, str]], ReadConnector]


class ConnectorPluginRegistry:
    """Explicit registry for trusted, workspace-isolated connector factories."""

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
        return tuple(reg.manifest for _, reg in sorted(self._registrations.items()))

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

        connector = registration.factory(context, MappingProxyType(dict(credentials)))
        if not isinstance(connector, ReadConnector):
            raise ConnectorSDKError(f"Connector plugin '{key}' does not implement verify_connection and fetch.")
        if connector.provider.strip().lower() != key:
            raise ConnectorSDKError("Connector factory returned an adapter for a different provider.")
        if "write" in registration.manifest.capabilities and not isinstance(connector, DestinationWriteConnector):
            raise ConnectorSDKError(
                "A write-capable connector must implement apply_destination_write and read_back_destination_record."
            )
        return connector


def _parse_plugin_allowlist(value: str) -> dict[str, tuple[str, str]]:
    """Parse provider=distribution@exact_version entries separated by semicolons."""
    parsed: dict[str, tuple[str, str]] = {}
    if not value.strip():
        return parsed
    for raw_item in value.split(";"):
        item = raw_item.strip()
        match = _ALLOWLIST_ITEM.fullmatch(item)
        if not match:
            raise ConnectorSDKError(
                "Trusted plugin allowlist entries must use provider=distribution@exact_version."
            )
        provider = match.group("provider")
        if provider in parsed:
            raise ConnectorSDKError(f"Duplicate trusted plugin allowlist entry: {provider}")
        distribution = re.sub(r"[-_.]+", "-", match.group("distribution")).lower()
        parsed[provider] = (distribution, match.group("version"))
    return parsed


def load_trusted_entrypoint_plugins(
    registry: ConnectorPluginRegistry,
    allowlist: str,
    *,
    discovered_entry_points: tuple[EntryPoint, ...] | None = None,
) -> tuple[str, ...]:
    """Load only exact provider/distribution/version matches from operator allowlist.

    Entry point loading executes installed package code in this process. The
    allowlist must therefore be writable only by deployment administrators.
    """
    approved = _parse_plugin_allowlist(allowlist)
    if not approved:
        return ()

    candidates = discovered_entry_points
    if candidates is None:
        candidates = tuple(entry_points(group=ENTRY_POINT_GROUP))

    by_provider: dict[str, list[EntryPoint]] = {}
    for candidate in candidates:
        by_provider.setdefault(candidate.name, []).append(candidate)

    loaded: list[str] = []
    for provider, (expected_distribution, expected_version) in sorted(approved.items()):
        matches = by_provider.get(provider, [])
        if len(matches) != 1:
            raise ConnectorSDKError(
                f"Expected exactly one installed entry point for approved connector '{provider}'."
            )
        candidate = matches[0]
        distribution = candidate.dist
        actual_name = re.sub(r"[-_.]+", "-", (distribution.name if distribution else "")).lower()
        actual_version = distribution.version if distribution else ""
        if actual_name != expected_distribution or actual_version != expected_version:
            raise ConnectorSDKError(
                f"Installed package identity/version does not match the allowlist for '{provider}'."
            )
        try:
            plugin_factory = candidate.load()
            plugin = plugin_factory()
        except Exception as exc:
            raise ConnectorSDKError(f"Trusted connector plugin '{provider}' failed during initialization: {type(exc).__name__}.") from None
        if not isinstance(plugin, ConnectorPlugin):
            raise ConnectorSDKError(
                f"Entry point for '{provider}' must return a ConnectorPlugin instance."
            )
        if plugin.manifest.provider != provider:
            raise ConnectorSDKError("Plugin manifest provider does not match its installed entry point.")
        if plugin.manifest.version != expected_version:
            raise ConnectorSDKError("Plugin manifest version does not match its pinned distribution version.")
        registry.register(plugin.manifest, plugin.factory)
        loaded.append(provider)
    return tuple(loaded)
