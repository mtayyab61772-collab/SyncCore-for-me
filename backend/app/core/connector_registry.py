"""Provider-neutral connector catalog.

Concrete vendor adapters are not embedded in this registry. Trusted connector
plugins declare their own capabilities through the Universal Connector SDK.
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
    """In-memory catalog for enabled connector runtimes."""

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
            raise KeyError(f"Unknown connector: {key}") from None

    def list(
        self,
        *,
        category: str | None = None,
        include_planned: bool = True,
    ) -> list[ConnectorDefinition]:
        items: Iterable[ConnectorDefinition] = self._definitions.values()
        if category:
            normalized_category = category.strip().lower()
            items = (item for item in items if item.category.lower() == normalized_category)
        if not include_planned:
            items = (item for item in items if item.implementation_status != "planned")
        return sorted(items, key=lambda item: (item.category, item.display_name))


def build_default_registry() -> ConnectorRegistry:
    registry = ConnectorRegistry()
    registry.register(ConnectorDefinition(
        provider="generic_rest",
        display_name="Generic REST API",
        category="general",
        implementation_status="implemented",
        supported_entities=("workspace_configured",),
        supported_operations=("read", "schema_discovery"),
        authentication="bearer_or_api_key_header_or_basic_or_oauth2_client_credentials",
        account_mode="workspace_connection",
        multi_account_ready=True,
        implementation_file="backend/app/connectors/generic_rest.py",
        notes=(
            "Provider-neutral REST adapter with per-workspace endpoint definitions. "
            "Disabled until an operator allowlists exact HTTPS API hostnames. "
            "Non-REST or custom API contracts require an independent SDK plugin."
        ),
    ))
    return registry


DEFAULT_CONNECTOR_REGISTRY = build_default_registry()


def get_connector_registry() -> ConnectorRegistry:
    return DEFAULT_CONNECTOR_REGISTRY
