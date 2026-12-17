from decimal import Decimal

import pytest

from app.semantic_mapping.catalog import DEFAULT_CONCEPT_REGISTRY, SemanticConcept, SemanticConceptRegistry
from app.semantic_mapping.engine import SemanticMappingEngine
from app.semantic_mapping.rules import MappingRule


def test_registry_exposes_versioned_business_concepts():
    concept = DEFAULT_CONCEPT_REGISTRY.get("inventory.on_hand.value")
    assert concept.schema_version == "1.0.0"
    assert concept.data_type == "decimal"
    assert DEFAULT_CONCEPT_REGISTRY.get("product.name").required is True


def test_registry_rejects_duplicate_concept_ids():
    concept = SemanticConcept(
        concept_id="product.name", target_path="product.name",
        label="Name", description="Duplicate", data_type="string",
    )
    with pytest.raises(ValueError, match="Duplicate semantic concept"):
        SemanticConceptRegistry([concept, concept])


def test_sap_netsuite_and_shopify_names_share_product_name_but_keep_ids_separate():
    engine = SemanticMappingEngine()
    samples = [
        ("sap_s4hana", {"Material Number": " SAP-1001 ", "Material Description": "  Dell   Laptop  "},
         "sap_material_number", "SAP-1001"),
        ("netsuite", {"Item ID": " NS-5001 ", "Display Name": "  Dell   Laptop  "},
         "netsuite_item_id", "NS-5001"),
        ("shopify", {"Product ID": " gid://shopify/Product/99 ", "Title": "  Dell   Laptop  ", "SKU": "DL-001"},
         "shopify_product_id", "gid://shopify/Product/99"),
    ]
    canonical_products = []
    for provider, record, identifier_key, expected_identifier in samples:
        result = engine.map_record(provider=provider, source_record_id="source-1", source_record=record)
        assert result.canonical is not None
        canonical_products.append(result.canonical)
        assert result.canonical.product.name == "Dell Laptop"
        assert result.canonical.identifiers[identifier_key] == expected_identifier

    assert canonical_products[0].identifiers.get("netsuite_item_id") is None
    assert canonical_products[1].identifiers.get("shopify_product_id") is None
    assert canonical_products[2].product.sku == "DL-001"


def test_ambiguous_inventory_and_price_fields_are_not_auto_mapped():
    result = SemanticMappingEngine().map_record(
        provider="sap_s4hana", source_record_id="sap-1",
        source_record={
            "Material Number": "MAT-1", "Material Description": "Pump",
            "Plant Stock": "150", "Material Price": "850.00",
        },
    )
    assert result.canonical is not None
    assert result.canonical.inventory.on_hand.value is None
    assert result.canonical.pricing.sales.amount is None
    pending = {issue.source_path for issue in result.issues if issue.code == "RULE_PENDING_APPROVAL"}
    assert pending == {"Plant Stock", "Material Price"}
    assert result.status == "needs_review"


def test_no_fuzzy_or_ai_matching_is_performed():
    result = SemanticMappingEngine().map_record(
        provider="sap_s4hana", source_record_id="sap-2",
        source_record={"material_number": "MAT-2", "material_description": "Motor"},
    )
    assert result.canonical is not None
    assert result.canonical.product.name is None
    assert result.canonical.identifiers == {}
    assert result.status == "needs_review"


def test_provider_specific_product_ids_are_not_mapped_to_sku():
    result = SemanticMappingEngine().map_record(
        provider="shopify", source_record_id="shopify-1",
        source_record={"Product ID": "gid://shopify/Product/1", "Title": "Pump"},
    )
    assert result.canonical is not None
    assert result.canonical.identifiers["shopify_product_id"] == "gid://shopify/Product/1"
    assert result.canonical.product.sku is None


def test_explicit_decimal_transformation_maps_sales_price():
    rules = [
        MappingRule(
            rule_id="approved-price-v1", provider="shopify",
            source_path="approved_price", concept_id="pricing.sales.amount",
            transforms=("to_decimal",), approved=True,
        ),
        MappingRule(
            rule_id="title-v1", provider="shopify", source_path="Title",
            concept_id="product.name", transforms=("trim",), approved=True,
        ),
    ]
    result = SemanticMappingEngine().map_record(
        provider="shopify", source_record_id="shopify-2",
        source_record={"Title": "Pump", "approved_price": "123.45"}, rules=rules,
    )
    assert result.canonical is not None
    assert result.canonical.pricing.sales.amount == Decimal("123.45")
    assert result.status == "ready"


def test_decimal_string_requires_an_explicit_conversion_rule():
    rule = MappingRule(
        rule_id="no-implicit-decimal-v1", provider="shopify",
        source_path="approved_price", concept_id="pricing.sales.amount",
        approved=True,
    )
    result = SemanticMappingEngine().map_record(
        provider="shopify", source_record_id="shopify-no-implicit",
        source_record={"Title": "Pump", "approved_price": "123.45"},
        rules=[
            rule,
            MappingRule(
                rule_id="title-v1", provider="shopify", source_path="Title",
                concept_id="product.name", transforms=("trim",), approved=True,
            ),
        ],
    )
    assert result.status == "invalid"
    assert any(
        "explicit to_decimal transformation" in issue.message
        for issue in result.issues
    )


def test_invalid_decimal_transformation_is_rejected():
    rules = [
        MappingRule(
            rule_id="bad-decimal-v1", provider="shopify",
            source_path="approved_price", concept_id="pricing.sales.amount",
            transforms=("to_decimal",), approved=True,
        ),
        MappingRule(
            rule_id="title-v1", provider="shopify", source_path="Title",
            concept_id="product.name", transforms=("trim",), approved=True,
        ),
    ]
    result = SemanticMappingEngine().map_record(
        provider="shopify", source_record_id="shopify-3",
        source_record={"Title": "Pump", "approved_price": "not-a-price"}, rules=rules,
    )
    assert result.status == "invalid"
    assert any(issue.code == "TRANSFORMATION_OR_VALIDATION_FAILED" for issue in result.issues)


def test_nested_source_paths_are_supported():
    rule = MappingRule(
        rule_id="nested-name-v1", provider="shopify", source_path="product.title",
        concept_id="product.name", transforms=("trim",), approved=True,
    )
    result = SemanticMappingEngine().map_record(
        provider="shopify", source_record_id="shopify-4",
        source_record={"product": {"title": "Nested Pump"}}, rules=[rule],
    )
    assert result.canonical is not None
    assert result.canonical.product.name == "Nested Pump"
    assert result.status == "ready"


def test_conflicting_rules_cannot_overwrite_the_same_canonical_concept():
    rules = [
        MappingRule(
            rule_id="title-v1", provider="shopify", source_path="Title",
            concept_id="product.name", transforms=("trim",), approved=True,
        ),
        MappingRule(
            rule_id="name-v1", provider="shopify", source_path="Name",
            concept_id="product.name", transforms=("trim",), approved=True,
        ),
    ]
    result = SemanticMappingEngine().map_record(
        provider="shopify", source_record_id="shopify-5",
        source_record={"Title": "Pump A", "Name": "Pump B"}, rules=rules,
    )
    assert result.status == "invalid"
    assert any("Conflicting source values" in issue.message for issue in result.issues)


def test_unapproved_custom_rule_never_writes_to_canonical_data():
    rules = [
        MappingRule(
            rule_id="pending-stock-v1", provider="sap_s4hana", source_path="stock",
            concept_id="inventory.on_hand.value", transforms=("to_decimal",), approved=False,
        ),
        MappingRule(
            rule_id="name-v1", provider="sap_s4hana", source_path="Material Description",
            concept_id="product.name", transforms=("trim",), approved=True,
        ),
    ]
    result = SemanticMappingEngine().map_record(
        provider="sap_s4hana", source_record_id="sap-3",
        source_record={"stock": "5", "Material Description": "Pump"}, rules=rules,
    )
    assert result.canonical is not None
    assert result.canonical.inventory.on_hand.value is None
    assert result.status == "needs_review"


def test_unknown_semantic_concept_is_rejected():
    rule = MappingRule(
        rule_id="unknown-concept-v1", provider="shopify", source_path="Title",
        concept_id="product.magic_guess", approved=True,
    )
    result = SemanticMappingEngine().map_record(
        provider="shopify", source_record_id="shopify-6",
        source_record={"Title": "Pump"}, rules=[rule],
    )
    assert result.status == "invalid"
    assert any(issue.code == "UNKNOWN_CONCEPT" for issue in result.issues)


def test_duplicate_source_path_rules_are_rejected():
    rules = [
        MappingRule(
            rule_id="title-1", provider="shopify", source_path="Title",
            concept_id="product.name", approved=True,
        ),
        MappingRule(
            rule_id="title-2", provider="shopify", source_path="Title",
            concept_id="product.description", approved=True,
        ),
    ]
    result = SemanticMappingEngine().map_record(
        provider="shopify", source_record_id="shopify-7",
        source_record={"Title": "Pump"}, rules=rules,
    )
    assert result.status == "invalid"
    assert any(issue.code == "DUPLICATE_SOURCE_RULE" for issue in result.issues)


def test_rejected_mapping_rule_is_an_error_and_is_never_applied():
    rule = MappingRule(
        rule_id="rejected-stock-v1",
        provider="shopify",
        source_path="inventory_count",
        concept_id="inventory.on_hand.value",
        transforms=("to_decimal",),
        approved=False,
        rejected=True,
        description="This stock mapping was rejected.",
    )
    result = SemanticMappingEngine().map_record(
        provider="shopify",
        source_record_id="shopify-rejected",
        source_record={"Title": "Pump", "inventory_count": "15"},
        rules=[
            rule,
            MappingRule(
                rule_id="approved-title-v1", provider="shopify", source_path="Title",
                concept_id="product.name", transforms=("trim",), approved=True,
            ),
        ],
    )
    assert result.status == "invalid"
    assert result.canonical is not None
    assert result.canonical.inventory.on_hand.value is None
    assert any(issue.code == "RULE_REJECTED" for issue in result.issues)