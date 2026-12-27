"""Workspace-scoped connector runtime.

The universal core depends only on the Connector SDK contracts and registry.
Generic REST is the baseline adapter; additional adapters are independently
installed, administrator-allowlisted SDK plugins.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any, Mapping
from uuid import UUID

from app.config import Settings, get_settings
from app.connectors.generic_rest import GenericRestError, GenericRestWorkspaceAdapter
from app.core.connector_contracts import ConnectionContext, ReadConnector
from app.core.destination_write_contracts import DestinationWriteConnector
from app.core.connector_sdk import (
    ConnectorManifest,
    ConnectorPluginRegistry,
    ConnectorSDKError,
    load_trusted_entrypoint_plugins,
)
from app.models import IntegrationConnection


class WorkspaceConnectorError(ValueError):
    """Safe configuration or capability error for a workspace connector."""


def _connection_context(connection: IntegrationConnection) -> ConnectionContext:
    connection_id = connection.id or UUID(int=0)
    workspace_id = connection.workspace_id or UUID(int=0)
    configuration = connection.configuration_json or {}
    if not isinstance(configuration, dict):
        raise WorkspaceConnectorError("Connection configuration must be a JSON object.")
    return ConnectionContext(
        connection_id=connection_id,
        workspace_id=workspace_id,
        provider=connection.provider,
        external_account_id=connection.external_account_id,
        configuration=dict(configuration),
        credential_ref=connection.credential_ref,
    )


@lru_cache(maxsize=8)
def _build_workspace_plugin_registry(
    generic_rest_allowed_hosts_csv: str,
    request_timeout_seconds: float,
    trusted_connector_plugins_csv: str,
) -> ConnectorPluginRegistry:
    """Build one immutable-after-startup registry per deployment configuration."""
    registry = ConnectorPluginRegistry()
    if generic_rest_allowed_hosts_csv.strip():
        def generic_rest_factory(context: ConnectionContext, credentials: Mapping[str, str]):
            return GenericRestWorkspaceAdapter(
                context,
                credentials,
                allowed_hosts_csv=generic_rest_allowed_hosts_csv,
                timeout_seconds=request_timeout_seconds,
            )

        registry.register(
            ConnectorManifest(
                provider="generic_rest",
                display_name="Generic REST API",
                category="general",
                version="1.0.0",
                entities=("configured_entity",),
                auth_methods=("bearer", "api_key_header", "basic", "oauth2_client_credentials"),
                capabilities=("read", "schema_discovery"),
                multi_account_safe=True,
            ),
            generic_rest_factory,
        )

    try:
        load_trusted_entrypoint_plugins(registry, trusted_connector_plugins_csv)
    except ConnectorSDKError as exc:
        # Fail closed: a bad trusted-plugin deployment must not silently expose
        # a partially loaded registry that operators might mistake as complete.
        raise WorkspaceConnectorError(str(exc)) from None
    return registry


def get_workspace_connector_registry(settings: Settings | None = None) -> ConnectorPluginRegistry:
    configured = settings or get_settings()
    return _build_workspace_plugin_registry(
        configured.generic_rest_allowed_hosts_csv,
        configured.request_timeout_seconds,
        configured.trusted_connector_plugins_csv,
    )


def build_workspace_connector(
    connection: IntegrationConnection,
    credentials: Mapping[str, str],
    settings: Settings | None = None,
) -> ReadConnector:
    context = _connection_context(connection)
    registry = get_workspace_connector_registry(settings)
    try:
        connector = registry.create(connection.provider, context, credentials)
    except (ConnectorSDKError, ValueError) as exc:
        raise WorkspaceConnectorError(str(exc)) from None
    if not isinstance(connector, ReadConnector):
        raise WorkspaceConnectorError("The connector registry returned an unsupported workspace adapter.")
    return connector


def build_workspace_destination_connector(
    connection: IntegrationConnection,
    credentials: Mapping[str, str],
    *,
    entity_type: str,
    settings: Settings | None = None,
) -> DestinationWriteConnector:
    context = _connection_context(connection)
    registry = get_workspace_connector_registry(settings)
    try:
        manifest = registry.get_manifest(connection.provider)
    except ConnectorSDKError:
        raise WorkspaceConnectorError("No qualified destination writer plugin is installed for the selected connection.") from None

    required_capabilities = {"read", "write", "idempotent_write", "source_version", "optimistic_concurrency"}
    missing = required_capabilities - set(manifest.capabilities)
    if missing or entity_type.strip().lower() not in manifest.entities:
        raise WorkspaceConnectorError("The selected provider/entity has no qualified destination writer registered.")

    try:
        connector = registry.create(connection.provider, context, credentials)
    except (ConnectorSDKError, ValueError) as exc:
        raise WorkspaceConnectorError(str(exc)) from None

    if not isinstance(connector, DestinationWriteConnector):
        raise WorkspaceConnectorError("The selected connector plugin does not implement the destination-write contract.")

    connector_context = getattr(connector, "context", None)
    if (
        connector.provider != connection.provider
        or connector_context is None
        or connector_context.connection_id != connection.id
        or connector_context.workspace_id != connection.workspace_id
        or connector_context.provider != connection.provider
    ):
        raise WorkspaceConnectorError("The destination writer is not bound to the selected workspace target connection.")
    return connector


async def verify_workspace_connector(provider: str, connector: ReadConnector) -> dict[str, Any]:
    if not isinstance(connector, ReadConnector) or connector.provider != provider:
        raise WorkspaceConnectorError("Selected connector does not match the workspace provider.")
    try:
        result = await connector.verify_connection(connector.context)
    except GenericRestError as exc:
        raise WorkspaceConnectorError(str(exc)) from None
    return {
        "connected": result.connected,
        "account_name": result.account_name,
        "account_id": result.account_id,
        "granted_scopes": list(result.granted_scopes),
        "message": result.message,
    }


async def fetch_workspace_data(
    provider: str,
    connector: ReadConnector,
    entity_type: str,
    *,
    limit: int = 50,
    cursor: str | None = None,
) -> dict[str, Any]:
    bounded_limit = max(1, min(int(limit), 100))
    if not isinstance(connector, ReadConnector) or connector.provider != provider:
        raise WorkspaceConnectorError("Selected connector does not match the workspace provider.")
    try:
        page = await connector.fetch(entity_type, connector.context, limit=bounded_limit, cursor=cursor)
    except GenericRestError as exc:
        raise WorkspaceConnectorError(str(exc)) from None
    data = {"items": list(page.records), **dict(page.metadata)}
    data["has_more"] = page.has_more
    if page.next_cursor:
        data["next_cursor"] = page.next_cursor
    return {"provider": provider, "entity_type": entity_type, "mode": "read_only", "data": data}
