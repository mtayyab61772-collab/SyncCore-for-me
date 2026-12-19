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


def test_shopify_single_variant_is_projected_to_canonical_product_sku():
    mapped = map_product_records(
        "shopify",
        [{
            "external_id": "gid://shopify/Product/1",
            "title": "  Product One  ",
            "variants": [{"id": "variant-1", "sku": "SKU-001", "price": "12.50"}],
        }],
        list(get_default_product_rules("shopify")),
    )
    assert mapped[0][1].status == "ready"
    assert mapped[0][1].canonical.product.name == "Product One"
    assert mapped[0][1].canonical.product.sku == "SKU-001"
    assert mapped[0][2] == "SKU-001"


def test_shopify_multiple_variants_are_not_collapsed_to_the_first_sku():
    mapped = map_product_records(
        "shopify",
        [{
            "external_id": "gid://shopify/Product/2",
            "title": "Multi Variant Product",
            "variants": [
                {"id": "variant-1", "sku": "SKU-001"},
                {"id": "variant-2", "sku": "SKU-002"},
            ],
        }],
        list(get_default_product_rules("shopify")),
    )
    result = mapped[0][1]
    assert result.status == "needs_review"
    assert result.canonical.product.sku is None
    assert mapped[0][2] is None
    assert "MULTI_VARIANT_PRODUCT_NOT_SUPPORTED_IN_PRODUCT_V1" in {
        issue.code for issue in result.issues
    }


def test_shopify_destination_payload_preview_builds_staging_contract():
    canonical = {
        "entity_type": "product",
        "schema_version": "1.0.0",
        "source": {"provider": "shopify", "record_id": "shopify-1"},
        "identifiers": {"shopify_product_id": "gid://shopify/Product/1"},
        "product": {"name": "Example Product", "description": None, "sku": "SKU-001"},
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
        _destination_rule("rule-title", "shopify", "product.name", "title"),
        _destination_rule("rule-sku", "shopify", "product.sku", "variants.0.sku"),
    ]
    preview = build_destination_payload_preview(
        provider="shopify", canonical=canonical, rules=rules
    )
    assert preview["status"] == "ready_for_review"
    assert preview["payload"]["title"] == "Example Product"
    assert preview["payload"]["variants"] == [{"sku": "SKU-001"}]
    assert preview["payload_format"] == "synccore_staging_contract_not_provider_api_request"
    assert preview["writable"] is False
    assert hash_payload_preview(preview) == hash_payload_preview(preview)


def test_sap_payload_requires_explicit_required_fields_and_approved_rules():
    canonical = {
        "entity_type": "product",
        "schema_version": "1.0.0",
        "source": {"provider": "shopify", "record_id": "shopify-1"},
        "identifiers": {},
        "product": {"name": "Example", "description": None, "sku": "SKU-001"},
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
        _destination_rule("rule-product", "sap_s4hana", "product.sku", "Product"),
        _destination_rule("rule-desc", "sap_s4hana", "product.name", "ProductDescription"),
        _destination_rule("rule-type", "sap_s4hana", "product.name", "ProductType", approved=False),
    ]
    preview = build_destination_payload_preview(
        provider="sap_s4hana", canonical=canonical, rules=rules
    )
    assert preview["status"] == "needs_review"
    assert preview["payload"]["Product"] == "SKU-001"
    assert preview["missing_required_fields"] == ["ProductType", "BaseUnit"]
    codes = {issue["code"] for issue in preview["issues"]}
    assert "DESTINATION_RULE_NOT_APPROVED" in codes
    assert "REQUIRED_DESTINATION_FIELD_MISSING" in codes
    assert preview["execution_enabled"] is False


def test_destination_payload_rejects_unapproved_or_unknown_provider_fields():
    canonical = {
        "product": {"name": "Example", "sku": "SKU-001"},
        "identifiers": {},
        "inventory": {},
        "pricing": {},
    }
    unsupported = _destination_rule("x", "shopify", "product.name", "adminAccessToken")
    preview = build_destination_payload_preview(
        provider="shopify", canonical=canonical, rules=[unsupported]
    )
    assert preview["status"] == "needs_review"
    assert preview["payload"] == {}
    assert preview["issues"][0]["code"] == "DESTINATION_PATH_NOT_ALLOWED"