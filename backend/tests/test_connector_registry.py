[Reading 54 lines from start (total: 54 lines, 0 remaining)]

from app.core.connector_registry import (
    ConnectorDefinition,
    ConnectorRegistry,
    get_connector_registry,
)


def test_default_registry_distinguishes_implemented_and_planned_connectors():
    registry = get_connector_registry()

    assert registry.get("shopify").implementation_status == "implemented"
    assert registry.get("sap_s4hana").implementation_status == "read_only"
    assert registry.get("zoho_inventory").implementation_status == "partial"
    assert registry.get("woocommerce").implementation_status == "planned"


def test_existing_connectors_are_not_marked_multi_account_ready_prematurely():
    registry = get_connector_registry()

    for provider in ("shopify", "sap_s4hana", "zoho_inventory"):
        assert registry.get(provider).multi_account_ready is False


def test_registry_can_filter_by_category_and_hide_planned_connectors():
    registry = get_connector_registry()

    erp_connectors = registry.list(category="erp")
    assert {item.provider for item in erp_connectors} == {"sap_s4hana", "erpnext"}

    implemented = registry.list(include_planned=False)
    assert all(item.implementation_status != "planned" for item in implemented)


def test_registry_rejects_duplicate_provider_keys():
    registry = ConnectorRegistry()
    definition = ConnectorDefinition(
        provider="example",
        display_name="Example",
        category="general",
        implementation_status="planned",
        supported_entities=(),
        supported_operations=(),
        authentication="none",
        account_mode="none",
        multi_account_ready=False,
    )
    registry.register(definition)

    try:
        registry.register(definition)
    except ValueError as exc:
        assert "already registered" in str(exc)
    else:
        raise AssertionError("Duplicate connector registration must be rejected.")
