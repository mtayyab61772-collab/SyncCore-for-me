[Reading 77 lines from start (total: 77 lines, 0 remaining)]

"""Account-scoped contracts shared by all future SyncCore connectors.

Existing provider clients are migrated to these contracts incrementally; this
module defines the boundary without changing their current request behavior.
"""
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, runtime_checkable
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ConnectionContext:
    """Safe runtime context for one workspace-owned external connection.

    credential_ref is a pointer to a secret manager entry, never the secret
    itself. Connector code must resolve secrets server-side.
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
    granted_scopes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ConnectorPage:
    records: tuple[dict[str, Any], ...]
    next_cursor: str | None = None
    has_more: bool = False
    metadata: Mapping[str, Any] = field(default_factory=dict)


@runtime_checkable
class ReadConnector(Protocol):
    """Minimum interface for a connector that can verify and read data."""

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
class WriteConnector(ReadConnector, Protocol):
    """Additional capability for providers with supported write operations."""

    async def upsert(
        self,
        entity_type: str,
        payload: Mapping[str, Any],
        context: ConnectionContext,
        *,
        idempotency_key: str,
    ) -> Mapping[str, Any]:
        ...
