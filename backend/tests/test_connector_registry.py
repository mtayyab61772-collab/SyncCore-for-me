from app.core.connector_registry import (
    ConnectorDefinition,
    ConnectorRegistry,
    get_connector_registry,
)


def test_default_catalog_contains_only_the_neutral_generic_rest_runtime():
    registry = get_connector_registry()
    items = registry.list()
    assert [item.provider for item in items] == ["generic_rest"]
    definition = registry.get("generic_rest")
    assert definition.implementation_status == "implemented"
    assert definition.multi_account_ready is True
    assert definition.supported_operations == ("read", "schema_discovery")


def test_catalog_can_filter_by_category():
    registry = get_connector_registry()
    assert {item.provider for item in registry.list(category="general")} == {"generic_rest"}
    assert registry.list(category="crm") == []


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
