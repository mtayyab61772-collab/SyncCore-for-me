from types import SimpleNamespace

from app.semantic_mapping.rules import get_default_product_rules
from app.services.destination_payloads import (
    build_destination_payload_preview,
    hash_payload_preview,
)
from app.services.sync_planner import map_product_records


def _destination_rule(
    rule_id,
    provider,
    canonical_path,
    target_path,
    *,
    approved=True,
    transforms=None,
):
    return SimpleNamespace(
        id=rule_id,
        provider=provider,
        canonical_path=canonical_path,
        target_path=target_path,
        approved=approved,
        approval_status="approved" if approved else "pending",
        transforms_json=list(transforms or []),
        value_map_json=None,
    )


def test_woocommerce_product_defaults_map_name_sku_but_not_ambiguous_price_fields():
    mapped = map_product_records(
        "woocommerce",
        [{
            "id": 123,
            "name": "  Woo Product  ",
            "sku": " WC-123 ",
            "description": "<p> Product detail </p>",
            "regular_price": "19.99",
            "sale_price": "17.99",
        }],
        list(get_default_product_rules("woocommerce")),
    )
    result = mapped[0][1]
    assert result.status == "ready"
    assert result.canonical.product.name == "Woo Product"
    assert result.canonical.product.sku == "WC-123"
    assert result.canonical.product.description == "<p> Product detail </p>"
    assert mapped[0][2] == "WC-123"
    # Price fields intentionally require explicit currency/tax context rules.
    assert result.canonical.pricing.sales.amount is None


def test_woocommerce_destination_payload_is_staging_only_and_requires_name_sku():
    canonical = {
        "entity_type": "product",
        "schema_version": "1.0.0",
        "source": {"provider": "woocommerce", "record_id": "woo-1"},
        "identifiers": {},
        "product": {"name": "Example Product", "description": "Description", "sku": "SKU-001"},
        "inventory": {
            "on_hand": {"value": None, "unit": None, "location_id": None},
            "reserved": {"value": None, "unit": None, "location_id": None},
            "available": {"value": None, "unit": None, "location_id": None},
        },
        "pricing": {
            "sales": {"amount": None, "currency": None},
            "cost": {"amount": None, "currency": None},
        },
    }
    rules = [
        _destination_rule("woo-name", "woocommerce", "product.name", "name"),
        _destination_rule("woo-sku", "woocommerce", "product.sku", "sku"),
        _destination_rule("woo-desc", "woocommerce", "product.description", "description"),
    ]
    preview = build_destination_payload_preview(
        provider="woocommerce", canonical=canonical, rules=rules
    )
    assert preview["status"] == "ready_for_review"
    assert preview["contract_id"] == "synccore.woocommerce.product-staging.v1"
    assert preview["payload"] == {
        "name": "Example Product",
        "description": "Description",
        "sku": "SKU-001",
    }
    assert preview["payload_format"] == "synccore_staging_contract_not_provider_api_request"
    assert preview["execution_enabled"] is False
    assert preview["writable"] is False
    assert "write adapter remains disabled" in preview["contract_notice"]


def test_woocommerce_destination_payload_missing_sku_cannot_be_ready():
    canonical = {
        "product": {"name": "Example Product", "description": None, "sku": None},
        "identifiers": {},
        "inventory": {},
        "pricing": {},
    }
    preview = build_destination_payload_preview(
        provider="woocommerce",
        canonical=canonical,
        rules=[_destination_rule("woo-name", "woocommerce", "product.name", "name")],
    )
    assert preview["status"] == "needs_review"
    assert preview["missing_required_fields"] == ["sku"]
    assert preview["execution_enabled"] is False