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

    registry.register(ConnectorDefinition(
        provider="generic_rest",
        display_name="Generic REST API",
        category="general",
        implementation_status="implemented",
        supported_entities=("workspace_configured",),
        supported_operations=("read", "schema_discovery"),
        authentication="bearer_or_api_key_header_or_basic",
        account_mode="workspace_connection",
        multi_account_ready=True,
        implementation_file="backend/app/connectors/generic_rest.py",
        notes=(
            "Read-only REST adapter with per-workspace endpoint definitions. "
            "Disabled until the operator allowlists the exact HTTPS API hostname "
            "using SYNCCORE_GENERIC_REST_ALLOWED_HOSTS."
        ),
    ))

    registry.register(ConnectorDefinition(
        provider="woocommerce",
        display_name="WooCommerce",
        category="ecommerce",
        implementation_status="read_only",
        supported_entities=("product", "order"),
        supported_operations=("read", "schema_discovery"),
        authentication="workspace_consumer_key_secret",
        account_mode="workspace_connection",
        multi_account_ready=True,
        implementation_file="backend/app/connectors/woocommerce_workspace.py",
        notes=(
            "Workspace-isolated WooCommerce REST API v3 adapter. HTTPS Basic Auth "
            "with per-connection consumer keys; products and orders are GET-only. "
            "No writes, webhooks or automatic sync are enabled."
        ),
    ))

    registry.register(ConnectorDefinition(
        provider="erpnext",
        display_name="ERPNext",
        category="erp",
        implementation_status="read_only",
        supported_entities=(
            "product", "contact", "company", "customer", "supplier", "address",
            "location", "warehouse", "inventory_balance", "sales_order",
            "purchase_order", "shipment", "invoice", "payment", "employee",
        ),
        supported_operations=("read", "schema_discovery"),
        authentication="workspace_api_key_secret",
        account_mode="workspace_connection",
        multi_account_ready=True,
        implementation_file="backend/app/connectors/erpnext_workspace.py",
        notes=(
            "Workspace-isolated Frappe/ERPNext REST adapter. Explicit DocType "
            "allowlist, API-key token auth, bounded GET-only reads and sanitized "
            "schema discovery. No writes, arbitrary RPC or automatic sync."
        ),
    ))

    registry.register(ConnectorDefinition(
        provider="hubspot",
        display_name="HubSpot",
        category="crm",
        implementation_status="read_only",
        supported_entities=("contact", "company"),
        supported_operations=("read", "schema_discovery"),
        authentication="workspace_private_app_token",
        account_mode="workspace_connection",
        multi_account_ready=True,
        implementation_file="backend/app/connectors/hubspot_workspace.py",
        notes=(
            "Workspace-isolated HubSpot CRM Objects API adapter for contacts and "
            "companies. Private-app bearer token, bounded GET-only reads and "
            "sanitized schema discovery. Deals and writes are not enabled."
        ),
    ))

    registry.register(ConnectorDefinition(
        provider="salesforce",
        display_name="Salesforce",
        category="crm",
        implementation_status="read_only",
        supported_entities=("contact", "company"),
        supported_operations=("read", "schema_discovery"),
        authentication="workspace_oauth_access_token",
        account_mode="workspace_connection",
        multi_account_ready=True,
        implementation_file="backend/app/connectors/salesforce_workspace.py",
        notes=(
            "Workspace-isolated Salesforce REST API v66.0 adapter for Contact "
            "and Account. Fixed SOQL field allowlists, validated nextRecordsUrl "
            "continuations, read-only sObject describe. No writes or automatic sync."
        ),
    ))

    planned = (
        ("bigcommerce", "BigCommerce", "ecommerce"),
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