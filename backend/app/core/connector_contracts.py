"""Shared, provider-neutral contracts for every SyncCore connector."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Protocol, runtime_checkable
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ConnectionContext:
    """Safe runtime context for one workspace-owned external connection.

    credential_ref is a pointer to a secret manager entry, never the secret
    itself. Connector code receives resolved credentials only from a trusted
    server-side factory after workspace authorization.
    """

    connection_id: UUID
    workspace_id: UUID
    provider: str
    external_account_id: str | None = None
    configuration: Mapping[str, Any] = field(default_factory=dict)
    credential_ref: str | None = None


@dataclass(frozen=True, slots=True)
class ConnectionCheck:
    connected: bool
    message: str
    account_name: str | None = None
    account_id: str | None = None
    granted_scopes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ConnectorPage:
    records: tuple[dict[str, Any], ...]
    next_cursor: str | None = None
    has_more: bool = False
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ConnectorEventEnvelope:
    """Normalized event envelope shared by webhook, polling and queue adapters.

    payload is the canonical business payload, not credentials or transport
    headers. Provider-specific fields that have no canonical mapping should be
    retained under payload['extensions'] by the adapter.
    """

    event_id: str
    workspace_id: UUID
    connection_id: UUID
    provider: str
    entity_type: str
    external_record_id: str
    event_type: str
    payload: Mapping[str, Any]
    source_version: str | None = None
    schema_version: str = "1"
    occurred_at: datetime | None = None
    received_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    trace_id: str | None = None

    def __post_init__(self) -> None:
        for name in ("event_id", "external_record_id", "event_type", "schema_version"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip() or len(value) > 512:
                raise ValueError(f"{name} must be a non-empty string of at most 512 characters.")
            if any(ord(character) < 32 for character in value):
                raise ValueError(f"{name} cannot contain control characters.")
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,59}", self.provider):
            raise ValueError("provider must be a normalized connector key.")
        if not re.fullmatch(r"[a-z][a-z0-9_.-]{0,99}", self.entity_type):
            raise ValueError("entity_type must be a normalized entity key.")
        if not isinstance(self.payload, Mapping):
            raise ValueError("payload must be a JSON object.")
        try:
            json.dumps(dict(self.payload), allow_nan=False)
        except (TypeError, ValueError):
            raise ValueError("payload must contain JSON-compatible values only.") from None
        for name in ("occurred_at", "received_at"):
            timestamp = getattr(self, name)
            if timestamp is not None and (
                not isinstance(timestamp, datetime)
                or timestamp.tzinfo is None
                or timestamp.utcoffset() is None
            ):
                raise ValueError(f"{name} must be a timezone-aware datetime.")

    @property
    def idempotency_key(self) -> str:
        """Stable per delivery identity, isolated by workspace and connection."""
        identity = [
            str(self.workspace_id),
            str(self.connection_id),
            self.provider,
            self.entity_type,
            self.external_record_id,
            self.event_id,
            self.source_version or "",
        ]
        encoded = json.dumps(identity, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "workspace_id": str(self.workspace_id),
            "connection_id": str(self.connection_id),
            "provider": self.provider,
            "entity_type": self.entity_type,
            "external_record_id": self.external_record_id,
            "event_type": self.event_type,
            "source_version": self.source_version,
            "schema_version": self.schema_version,
            "occurred_at": self.occurred_at.isoformat() if self.occurred_at else None,
            "received_at": self.received_at.isoformat(),
            "trace_id": self.trace_id,
            "payload": dict(self.payload),
            "idempotency_key": self.idempotency_key,
        }


@runtime_checkable
class ReadConnector(Protocol):
    """Minimum interface for any connector that can verify and read data."""

    provider: str

    async def verify_connection(
        self, context: ConnectionContext
    ) -> ConnectionCheck:
        ...

    async def fetch(
        self,
        entity_type: str,
        context: ConnectionContext,
        *,
        cursor: str | None = None,
        limit: int = 100,
    ) -> ConnectorPage:
        ...


@runtime_checkable
class SchemaDiscoveryConnector(ReadConnector, Protocol):
    """Optional capability for discovering provider entity schemas."""

    async def discover_schema(
        self,
        entity_type: str,
        context: ConnectionContext,
    ) -> Mapping[str, Any]:
        ...


@runtime_checkable
class WebhookIngestionConnector(Protocol):
    """Optional capability for authenticating and normalizing inbound webhooks."""

    provider: str

    async def parse_webhook(
        self,
        headers: Mapping[str, str],
        body: bytes,
        context: ConnectionContext,
    ) -> ConnectorEventEnvelope:
        ...


@runtime_checkable
class WriteConnector(ReadConnector, Protocol):
    """Optional write capability; callers must still enforce SyncCore policies."""

    async def upsert(
        self,
        entity_type: str,
        payload: Mapping[str, Any],
        context: ConnectionContext,
        *,
        idempotency_key: str,
    ) -> Mapping[str, Any]:
        ...