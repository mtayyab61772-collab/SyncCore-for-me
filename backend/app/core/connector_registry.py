"""Central catalog for SyncCore provider connectors.

The catalog describes verified code capability separately from product plans.
It does not claim that a connector is multi-account capable until its adapter
actually consumes a ConnectionContext and account-specific credentials.
"""
from dataclasses import asdict, dataclass
from typing import Iterable


@dataclass(frozen=True, slots=True)
class ConnectorDefinition:
    provider: str
    display_name: str
    category: str
    implementation_status: str
    supported_entities: tuple[str, ...]
    supported_operations: tuple[str, ...]
    authentication: str
    account_mode: str
    multi_account_ready: bool
    implementation_file: str | None = None
    notes: str = ""

    def to_dict(self) -> dict:
        data = asdict(self)
        data["supported_entities"] = list(self.supported_entities)
        data["supported_operations"] = list(self.supported_operations)
        return data


class ConnectorRegistry:
    """In-memory, deterministic provider catalog."""

    def __init__(self) -> None:
        self._definitions: dict[str, ConnectorDefinition] = {}

    def register(self, definition: ConnectorDefinition) -> None:
        key = definition.provider.strip().lower()
        if not key:
            raise ValueError("Connector provider key cannot be empty.")
        if key in self._definitions:
            raise ValueError(f"Connector is already registered: {key}")
        self._definitions[key] = definition

    def get(self, provider: str) -> ConnectorDefinition:
        key = provider.strip().lower()
        try:
            return self._definitions[key]
        except KeyError:
            raise KeyError(f"Unknown SyncCore connector: {key}") from None

    def list(
        self,
        *,
        category: str | None = None,
        include_planned: bool = True,
    ) -> list[ConnectorDefinition]:
        items: Iterable[ConnectorDefinition] = self._definitions.values()
        if category:
            normalized_category = category.strip().lower()
            items = (
                item for item in items
                if item.category.lower() == normalized_category
            )
        if not include_planned:
            items = (
                item for item in items
                if item.implementation_status != "planned"
            )
        return sorted(items, key=lambda item: (item.category, item.display_name))


def build_default_registry() -> ConnectorRegistry:
    registry = ConnectorRegistry()

    registry.register(ConnectorDefinition(
        provider="shopify",
        display_name="Shopify",
        category="ecommerce",
        implementation_status="implemented",
        supported_entities=(
            "product", "variant", "order", "inventory", "location",
        ),
        supported_operations=("read", "webhook_ingestion"),
        authentication="workspace_client_credentials_grant",
        account_mode="workspace_connection",
        multi_account_ready=True,
        implementation_file="backend/app/connectors/shopify.py",
        notes=(
            "Workspace verification and read-only data requests resolve each "
            "connection's own shop domain, client ID and client secret. Writes "
            "and synchronization remain disabled."
        ),
    ))

    registry.register(ConnectorDefinition(
        provider="sap_s4hana",
        display_name="SAP S/4HANA Cloud",
        category="erp",
        implementation_status="read_only",
        supported_entities=(
            "product", "business_partner", "sales_order", "material_stock",
        ),
        supported_operations=("read",),
        authentication="workspace_sandbox_api_key",
        account_mode="workspace_connection",
        multi_account_ready=True,
        implementation_file="backend/app/connectors/sap_s4hana.py",
        notes=(
            "Each workspace connection supplies its own API key for the "
            "approved shared public read-only sandbox. Customer-tenant URLs, "
            "OAuth and business-record writes are not enabled."
        ),
    ))

    registry.register(ConnectorDefinition(
        provider="zoho_inventory",
        display_name="Zoho Inventory",
        category="inventory",
        implementation_status="partial",
        supported_entities=(
            "item", "contact", "sales_order", "warehouse",
            "inventory_adjustment", "package", "shipment",
        ),
        supported_operations=("read_client_available",),
        authentication="oauth_refresh_token",
        account_mode="single_environment_config",
        multi_account_ready=False,
        implementation_file="backend/app/connectors/zoho_inventory.py",
        notes=(
            "REST resource client exists; the main API currently uses it "
            "primarily for connection verification, not full dashboard flows."
        ),
    ))

    planned = (
        ("woocommerce", "WooCommerce", "ecommerce"),
        ("bigcommerce", "BigCommerce", "ecommerce"),
        ("erpnext", "ERPNext", "erp"),
        ("salesforce", "Salesforce", "crm"),
        ("hubspot", "HubSpot", "crm"),
        ("generic_rest", "Generic REST API", "general"),
    )
    for provider, display_name, category in planned:
        registry.register(ConnectorDefinition(
            provider=provider,
            display_name=display_name,
            category=category,
            implementation_status="planned",
            supported_entities=(),
            supported_operations=(),
            authentication="not_implemented",
            account_mode="per_connection_pending",
            multi_account_ready=False,
            notes="Planned connector; no working adapter is present in this codebase yet.",
        ))

    return registry


DEFAULT_CONNECTOR_REGISTRY = build_default_registry()


def get_connector_registry() -> ConnectorRegistry:
    return DEFAULT_CONNECTOR_REGISTRY
