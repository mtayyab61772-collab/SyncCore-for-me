"""Workspace-scoped, read-only connector construction and operations.

Each operation builds a provider client from the selected connection's
credential reference. Secrets are resolved by the authenticated workspace API;
they are never stored in connector configuration or shared global clients.
"""
from __future__ import annotations

import re
from typing import Any

from app.config import Settings, get_settings
from app.connectors.sap_s4hana import SAPS4HANAConnector
from app.connectors.shopify import ShopifyConnector
from app.models import IntegrationConnection


class WorkspaceConnectorError(ValueError):
    """Safe configuration or capability error for a workspace connector."""


def _required_secret(credentials: dict[str, str], name: str, provider: str) -> str:
    value = credentials.get(name)
    if not isinstance(value, str) or not value.strip():
        raise WorkspaceConnectorError(
            f"The {provider} connection is missing the required '{name}' credential."
        )
    return value.strip()


def _shop_domain(connection: IntegrationConnection) -> str:
    configuration = connection.configuration_json or {}
    raw = configuration.get("shop_domain") or connection.external_account_id or ""
    domain = str(raw).strip().lower()
    # Accept only a bare myshopify.com host; never accept URLs, ports or paths.
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.myshopify\.com", domain):
        raise WorkspaceConnectorError(
            "Set this Shopify connection's shop_domain to its bare *.myshopify.com hostname."
        )
    return domain


def build_workspace_connector(
    connection: IntegrationConnection,
    credentials: dict[str, str],
    settings: Settings | None = None,
) -> ShopifyConnector | SAPS4HANAConnector:
    """Build an isolated provider client using only this connection's secrets."""
    base_settings = settings or get_settings()

    if connection.provider == "shopify":
        domain = _shop_domain(connection)
        client_id = _required_secret(credentials, "client_id", "Shopify")
        client_secret = _required_secret(credentials, "client_secret", "Shopify")
        scoped_settings = base_settings.model_copy(update={
            "shopify_shop_domain": domain,
            "shopify_client_id": client_id,
            "shopify_client_secret": client_secret,
        })
        return ShopifyConnector(scoped_settings)

    if connection.provider == "sap_s4hana":
        api_key = _required_secret(credentials, "api_key", "SAP S/4HANA")
        # SAP remains pinned to the existing approved public, read-only sandbox.
        # Customer-specific SAP tenant URLs/auth flows are intentionally not enabled.
        scoped_settings = base_settings.model_copy(update={"sap_api_key": api_key})
        return SAPS4HANAConnector(scoped_settings)

    raise WorkspaceConnectorError(
        f"Workspace credential integration is not implemented for provider '{connection.provider}'."
    )


async def verify_workspace_connector(
    provider: str,
    connector: ShopifyConnector | SAPS4HANAConnector,
) -> dict[str, Any]:
    """Run a minimal provider-authenticated read-only verification request."""
    if provider == "shopify" and isinstance(connector, ShopifyConnector):
        result = await connector.get_shop_and_scopes()
        shop = result.get("shop") or {}
        returned_domain = str(shop.get("domain") or "").strip().lower()
        expected_domain = str(connector.settings.shopify_shop_domain or "").strip().lower()
        if not returned_domain or returned_domain != expected_domain:
            raise WorkspaceConnectorError(
                "The Shopify store identity did not match this workspace connection."
            )
        return {
            "connected": True,
            "account_name": shop.get("name") or returned_domain,
            "account_id": returned_domain,
            "granted_scopes": list(result.get("granted_scopes") or []),
            "message": "Shopify connection verified with a read-only shop query.",
        }

    if provider == "sap_s4hana" and isinstance(connector, SAPS4HANAConnector):
        result = await connector.get_status()
        if not result.get("connected"):
            return {
                "connected": False,
                "account_name": "SAP public read-only sandbox",
                "account_id": "sandbox.api.sap.com",
                "granted_scopes": [],
                "message": result.get("message") or "SAP connection verification failed.",
            }
        return {
            "connected": True,
            "account_name": "SAP public read-only sandbox",
            "account_id": "sandbox.api.sap.com",
            "granted_scopes": [],
            "message": "SAP API key verified with a read-only OData request.",
        }

    raise WorkspaceConnectorError("This provider does not support workspace verification yet.")


async def fetch_workspace_data(
    provider: str,
    connector: ShopifyConnector | SAPS4HANAConnector,
    entity_type: str,
    *,
    limit: int = 50,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Fetch a bounded page of records; this service exposes no write operation."""
    bounded_limit = max(1, min(int(limit), 100))

    if provider == "shopify" and isinstance(connector, ShopifyConnector):
        if entity_type == "products":
            data = await connector.get_products(first=bounded_limit, after=cursor)
        elif entity_type == "orders":
            if cursor:
                data = await connector.get_recent_orders(first=bounded_limit)
            else:
                data = await connector.get_recent_orders(first=bounded_limit)
        elif entity_type == "inventory":
            data = await connector.get_inventory_levels(first=bounded_limit)
        else:
            raise WorkspaceConnectorError(
                "Shopify supports workspace reads for products, orders and inventory."
            )
        return {"provider": provider, "entity_type": entity_type, "mode": "read_only", "data": data}

    if provider == "sap_s4hana" and isinstance(connector, SAPS4HANAConnector):
        allowed_resources = {"products", "business-partners", "sales-orders", "material-stock"}
        if entity_type not in allowed_resources:
            raise WorkspaceConnectorError(
                "SAP supports workspace reads for products, business-partners, sales-orders and material-stock."
            )
        data = await connector.get_collection(entity_type, top=bounded_limit)
        return {"provider": provider, "entity_type": entity_type, "mode": "read_only", "data": data}

    raise WorkspaceConnectorError("This provider does not support workspace reads yet.")

[executed on device: DESKTOP-4C8LBMF (268e89c4-fa17-4b03-959e-10daa79d4576)]