from app.core.connector_registry import (
    ConnectorDefinition,
    ConnectorRegistry,
    get_connector_registry,
)


def test_default_registry_distinguishes_implemented_and_planned_connectors():
    registry = get_connector_registry()

    assert registry.get("zoho_inventory").implementation_status == "partial"
    assert registry.get("woocommerce").implementation_status == "read_only"
    assert registry.get("woocommerce").supported_entities == ("product", "order")
    assert registry.get("erpnext").implementation_status == "read_only"
    assert registry.get("erpnext").supported_entities == (
        "product", "contact", "company", "customer", "supplier", "address",
        "location", "warehouse", "inventory_balance", "sales_order",
        "purchase_order", "shipment", "invoice", "payment", "employee",
    )
    assert registry.get("hubspot").implementation_status == "read_only"
    assert registry.get("hubspot").supported_entities == ("contact", "company")
    assert registry.get("salesforce").implementation_status == "read_only"
    assert registry.get("salesforce").supported_entities == ("contact", "company")


def test_workspace_integrated_connectors_are_multi_account_ready():
    registry = get_connector_registry()

    assert registry.get("zoho_inventory").multi_account_ready is False
    assert registry.get("woocommerce").multi_account_ready is True
    assert registry.get("erpnext").multi_account_ready is True
    assert registry.get("hubspot").multi_account_ready is True
    assert registry.get("salesforce").multi_account_ready is True


def test_registry_can_filter_by_category_and_hide_planned_connectors():
    registry = get_connector_registry()

    erp_connectors = registry.list(category="erp")
    assert {item.provider for item in erp_connectors} == {"erpnext"}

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