"""Workspace-scoped provider adapter construction and shared connector operations."""
from __future__ import annotations

from typing import Any, Mapping
from uuid import UUID

from app.config import Settings, get_settings
from app.connectors.generic_rest import (
    GenericRestError,
    GenericRestWorkspaceAdapter,
)
from app.connectors.hubspot_workspace import HubSpotError, HubSpotWorkspaceAdapter
from app.connectors.salesforce_workspace import SalesforceError, SalesforceWorkspaceAdapter
from app.connectors.erpnext_workspace import ERPNextError, ERPNextWorkspaceAdapter
from app.connectors.woocommerce_workspace import WooCommerceError, WooCommerceWorkspaceAdapter
from app.core.connector_contracts import ConnectionContext, ReadConnector
from app.core.destination_write_contracts import DestinationWriteConnector
from app.core.connector_sdk import (
    ConnectorManifest,
    ConnectorPluginRegistry,
    ConnectorSDKError,
)
from app.models import IntegrationConnection


class WorkspaceConnectorError(ValueError):
    """Safe configuration or capability error for a workspace connector."""


def _required_secret(credentials: Mapping[str, str], name: str, provider: str) -> str:
    value = credentials.get(name)
    if not isinstance(value, str) or not value.strip():
        raise WorkspaceConnectorError(
            f"The {provider} connection is missing the required '{name}' credential."
        )
    return value.strip()


def _connection_context(connection: IntegrationConnection) -> ConnectionContext:
    """Create the immutable, non-secret context passed through the connector SDK."""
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


def _build_workspace_plugin_registry(settings: Settings) -> ConnectorPluginRegistry:
    """Register only trusted adapters whose workspace implementations exist."""
    registry = ConnectorPluginRegistry()

    def erpnext_factory(context: ConnectionContext, credentials: Mapping[str, str]):
        return ERPNextWorkspaceAdapter(
            context,
            credentials,
            timeout_seconds=settings.request_timeout_seconds,
        )

    registry.register(
        ConnectorManifest(
            provider="erpnext",
            display_name="ERPNext",
            category="erp",
            version="1.0.0",
            entities=(
                "product", "contact", "company", "customer", "supplier", "address",
                "location", "warehouse", "inventory_balance", "sales_order",
                "purchase_order", "shipment", "invoice", "payment", "employee",
            ),
            auth_methods=("api_key", "api_secret"),
            capabilities=("read", "schema_discovery"),
            multi_account_safe=True,
            documentation_url="https://docs.frappe.io/framework/user/en/api/rest",
        ),
        erpnext_factory,
    )

    def hubspot_factory(context: ConnectionContext, credentials: Mapping[str, str]):
        return HubSpotWorkspaceAdapter(
            context,
            credentials,
            timeout_seconds=settings.request_timeout_seconds,
        )

    def salesforce_factory(context: ConnectionContext, credentials: Mapping[str, str]):
        return SalesforceWorkspaceAdapter(
            context,
            credentials,
            timeout_seconds=settings.request_timeout_seconds,
        )

    registry.register(
        ConnectorManifest(
            provider="salesforce",
            display_name="Salesforce",
            category="crm",
            version="1.0.0",
            entities=("contact", "company"),
            auth_methods=("access_token",),
            capabilities=("read", "schema_discovery"),
            multi_account_safe=True,
            documentation_url="https://developer.salesforce.com/docs/platform/api-rest/overview",
        ),
        salesforce_factory,
    )

    registry.register(
        ConnectorManifest(
            provider="hubspot",
            display_name="HubSpot",
            category="crm",
            version="1.0.0",
            entities=("contact", "company"),
            auth_methods=("private_app_token",),
            capabilities=("read", "schema_discovery"),
            multi_account_safe=True,
            documentation_url="https://developers.hubspot.com/docs/api-reference/latest/crm/understanding-the-crm",
        ),
        hubspot_factory,
    )

    def woocommerce_factory(context: ConnectionContext, credentials: Mapping[str, str]):
        return WooCommerceWorkspaceAdapter(
            context,
            credentials,
            timeout_seconds=settings.request_timeout_seconds,
        )

    registry.register(
        ConnectorManifest(
            provider="woocommerce",
            display_name="WooCommerce",
            category="ecommerce",
            version="1.0.0",
            entities=("product", "order"),
            auth_methods=("consumer_key", "consumer_secret"),
            capabilities=("read", "schema_discovery"),
            multi_account_safe=True,
            documentation_url="https://developer.woocommerce.com/docs/apis/rest-api/",
        ),
        woocommerce_factory,
    )
    # Generic REST is intentionally not registered at all until an operator
    # configures an exact API-host allowlist in the service environment.
    if settings.generic_rest_allowed_hosts_csv.strip():
        def generic_rest_factory(
            context: ConnectionContext,
            credentials: Mapping[str, str],
        ):
            return GenericRestWorkspaceAdapter(
                context,
                credentials,
                allowed_hosts_csv=settings.generic_rest_allowed_hosts_csv,
                timeout_seconds=settings.request_timeout_seconds,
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
    return registry


def get_workspace_connector_registry(
    settings: Settings | None = None,
) -> ConnectorPluginRegistry:
    return _build_workspace_plugin_registry(settings or get_settings())


def build_workspace_connector(
    connection: IntegrationConnection,
    credentials: Mapping[str, str],
    settings: Settings | None = None,
    ) -> ReadConnector:
    """Create the selected adapter through the shared SDK and isolated context."""
    context = _connection_context(connection)
    registry = get_workspace_connector_registry(settings)
    try:
        connector = registry.create(connection.provider, context, credentials)
    except WorkspaceConnectorError:
        raise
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
    """Resolve only a trusted, explicitly write-capable workspace plugin.

    Read adapters are never promoted to writers. The plugin manifest must
    declare the complete safety contract, and the created adapter must bind
    itself to the exact workspace connection selected by the execution route.
    """
    context = _connection_context(connection)
    registry = get_workspace_connector_registry(settings)
    try:
        manifest = registry.get_manifest(connection.provider)
    except ConnectorSDKError as exc:
        raise WorkspaceConnectorError(str(exc)) from None

    required_capabilities = {
        "read", "write", "idempotent_write",
        "source_version", "optimistic_concurrency",
    }
    missing = required_capabilities - set(manifest.capabilities)
    if missing or entity_type.strip().lower() not in manifest.entities:
        raise WorkspaceConnectorError(
            "The selected provider/entity has no qualified destination writer registered."
        )

    try:
        connector = registry.create(connection.provider, context, credentials)
    except (ConnectorSDKError, ValueError) as exc:
        raise WorkspaceConnectorError(str(exc)) from None

    if not isinstance(connector, DestinationWriteConnector):
        raise WorkspaceConnectorError(
            "The selected provider plugin does not implement the destination-write contract."
        )

    connector_context = getattr(connector, "context", None)
    if (
        connector.provider != connection.provider
        or connector_context is None
        or connector_context.connection_id != connection.id
        or connector_context.workspace_id != connection.workspace_id
        or connector_context.provider != connection.provider
    ):
        raise WorkspaceConnectorError(
            "The destination writer is not bound to the selected workspace target connection."
        )
    return connector


async def verify_workspace_connector(
    provider: str,
    connector: ReadConnector,
) -> dict[str, Any]:
    """Verify remote account identity through the shared connector contract."""
    if isinstance(connector, ReadConnector):
        if connector.provider != provider:
            raise WorkspaceConnectorError("Selected connector does not match the workspace provider.")
        try:
            result = await connector.verify_connection(connector.context)
        except (GenericRestError, WooCommerceError, ERPNextError, HubSpotError, SalesforceError) as exc:
            raise WorkspaceConnectorError(str(exc)) from None
        return {
            "connected": result.connected,
            "account_name": result.account_name,
            "account_id": result.account_id,
            "granted_scopes": list(result.granted_scopes),
            "message": result.message,
        }

    raise WorkspaceConnectorError("This provider does not support workspace verification yet.")


async def fetch_workspace_data(
    provider: str,
    connector: ReadConnector,
    entity_type: str,
    *,
    limit: int = 50,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Fetch a bounded page through the generic connector protocol."""
    bounded_limit = max(1, min(int(limit), 100))

    if isinstance(connector, ReadConnector):
        if connector.provider != provider:
            raise WorkspaceConnectorError("Selected connector does not match the workspace provider.")
        try:
            page = await connector.fetch(
                entity_type,
                connector.context,
                limit=bounded_limit,
                cursor=cursor,
            )
        except (GenericRestError, WooCommerceError, ERPNextError, HubSpotError, SalesforceError) as exc:
            raise WorkspaceConnectorError(str(exc)) from None
        data = {"items": list(page.records), **dict(page.metadata)}
        data["has_more"] = page.has_more
        if page.next_cursor:
            data["next_cursor"] = page.next_cursor
        return {
            "provider": provider,
            "entity_type": entity_type,
            "mode": "read_only",
            "data": data,
        }

    raise WorkspaceConnectorError("This provider does not support workspace reads yet.")
