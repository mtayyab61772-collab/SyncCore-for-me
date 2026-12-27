import pytest

from app.semantic_mapping.entity_catalog import DEFAULT_ENTITY_REGISTRY
from app.semantic_mapping.rules import MappingRule
from app.semantic_mapping.universal_engine import UniversalSemanticMappingEngine


def rule(provider, entity, source, concept, transforms=(), approved=True, rejected=False):
    return MappingRule(
        rule_id=f"{provider}-{entity}-{source}",
        provider=provider,
        entity_type=entity,
        source_path=source,
        concept_id=concept,
        transforms=transforms,
        approved=approved,
        rejected=rejected,
    )


def test_canonical_catalog_contains_cross_domain_entities_and_versioned_fields():
    entities = DEFAULT_ENTITY_REGISTRY.list()
    keys = {item.entity_type for item in entities}
    assert len(entities) == 18
    assert {
        "product", "contact", "company", "customer", "supplier", "address",
        "location", "warehouse", "inventory_balance", "sales_order",
        "sales_order_line", "purchase_order", "purchase_order_line", "shipment",
        "invoice", "invoice_line", "payment", "employee",
    }.issubset(keys)

    contact = DEFAULT_ENTITY_REGISTRY.get("contact")
    email = next(field for field in contact.fields if field.name == "email")
    assert email.concept_id == "contact.email"
    assert email.target_path == "attributes.email"
    assert email.identity_candidate is True
    assert contact.identity_policy == "explicit_review_only"


def test_universal_engine_maps_crm_contact_with_explicit_approved_rules():
    mapper = UniversalSemanticMappingEngine()
    result = mapper.map_record(
        provider="example_crm_target",
        entity_type="contact",
        source_record={
            "Id": "003xx",
            "FirstName": "  Ada ",
            "LastName": "Lovelace  ",
            "Email": "ADA@EXAMPLE.COM ",
            "Title": "Analytical Engine Researcher",
        },
        source_record_id="003xx",
        rules=[
            rule("example_crm_target", "contact", "FirstName", "contact.first_name", ("trim",)),
            rule("example_crm_target", "contact", "LastName", "contact.last_name", ("trim",)),
            rule("example_crm_target", "contact", "Email", "contact.email", ("trim", "lowercase")),
            rule("example_crm_target", "contact", "Title", "contact.job_title", ("trim",)),
        ],
    )
    assert result.status == "ready"
    assert result.canonical["source"] == {"provider": "example_crm_target", "record_id": "003xx"}
    assert result.canonical["attributes"]["first_name"] == "Ada"
    assert result.canonical["attributes"]["email"] == "ada@example.com"
    assert result.applied_rule_ids == [
        "example_crm_target-contact-FirstName",
        "example_crm_target-contact-LastName",
        "example_crm_target-contact-Email",
        "example_crm_target-contact-Title",
    ]
    assert result.identity_candidates == ["email"]
    assert result.identity_policy == "explicit_review_only"
    assert result.writes_performed == 0
    assert result.execution_enabled is False


def test_universal_engine_maps_sales_order_money_and_timestamps_strictly():
    mapper = UniversalSemanticMappingEngine()
    result = mapper.map_record(
        provider="example_erp",
        entity_type="sales_order",
        source_record={
            "doc_no": "SO-100",
            "state": "confirmed",
            "grand_total": "125.75",
            "currency": "USD",
            "created": "2026-12-21T10:30:00+05:00",
        },
        rules=[
            rule("example_erp", "sales_order", "doc_no", "sales_order.order_number", ("trim",)),
            rule("example_erp", "sales_order", "state", "sales_order.status", ("lowercase",)),
            rule("example_erp", "sales_order", "grand_total", "sales_order.total_amount", ("to_decimal",)),
            rule("example_erp", "sales_order", "currency", "sales_order.currency"),
            rule("example_erp", "sales_order", "created", "sales_order.placed_at"),
        ],
    )
    assert result.status == "ready"
    assert result.canonical["attributes"]["order_number"] == "SO-100"
    assert result.canonical["attributes"]["total_amount"] == "125.75"
    assert result.canonical["attributes"]["currency"] == "USD"
    assert result.canonical["attributes"]["placed_at"] == "2026-12-21T10:30:00+05:00"


def test_universal_engine_never_auto_applies_pending_or_rejected_rules():
    mapper = UniversalSemanticMappingEngine()
    result = mapper.map_record(
        provider="crm_x",
        entity_type="company",
        source_record={"company_name": "Example Ltd", "tax_no": "not-public"},
        rules=[
            rule("crm_x", "company", "company_name", "company.name", approved=False),
            rule("crm_x", "company", "tax_no", "company.tax_id", rejected=True),
        ],
    )
    assert result.status == "invalid"
    assert result.canonical["attributes"] == {}
    codes = {issue.code for issue in result.issues}
    assert "RULE_PENDING_APPROVAL" in codes
    assert "RULE_REJECTED" in codes
    assert all("not-public" not in issue.message for issue in result.issues)


def test_universal_engine_rejects_cross_entity_concepts_and_invalid_types():
    mapper = UniversalSemanticMappingEngine()
    wrong_entity = mapper.map_record(
        provider="crm_x",
        entity_type="contact",
        source_record={"name": "Ada"},
        rules=[rule("crm_x", "contact", "name", "company.name")],
    )
    assert wrong_entity.status == "invalid"
    assert wrong_entity.issues[0].code == "UNKNOWN_OR_CROSS_ENTITY_CONCEPT"

    invalid_email = mapper.map_record(
        provider="crm_x",
        entity_type="contact",
        source_record={"email": "not-an-email"},
        rules=[rule("crm_x", "contact", "email", "contact.email")],
    )
    assert invalid_email.status == "invalid"
    assert any(issue.code == "CANONICAL_VALUE_VALIDATION_FAILED" for issue in invalid_email.issues)


def test_universal_engine_does_not_treat_missing_required_fields_as_ready():
    mapper = UniversalSemanticMappingEngine()
    result = mapper.map_record(
        provider="erp_x",
        entity_type="supplier",
        source_record={"supplier_code": "SUP-1"},
        rules=[rule("erp_x", "supplier", "supplier_code", "supplier.supplier_number")],
    )
    assert result.status == "needs_review"
    assert any(issue.code == "REQUIRED_CANONICAL_FIELD_MISSING" for issue in result.issues)


def test_universal_engine_rejects_ambiguous_conflicting_rules_and_oversized_records():
    mapper = UniversalSemanticMappingEngine()
    duplicate = mapper.map_record(
        provider="crm_x",
        entity_type="company",
        source_record={"name_a": "A", "name_b": "B"},
        rules=[
            rule("crm_x", "company", "name_a", "company.name"),
            rule("crm_x", "company", "name_b", "company.name"),
        ],
    )
    assert duplicate.status == "invalid"
    assert any(issue.code == "DUPLICATE_CANONICAL_TARGET" for issue in duplicate.issues)

    with pytest.raises(ValueError, match="256 KiB"):
        mapper.map_record(
            provider="crm_x",
            entity_type="contact",
            source_record={"notes": "x" * 270_000},
            rules=[],
        )



def test_universal_engine_preserves_vendor_neutral_product_v1_paths():
    from app.semantic_mapping.rules import get_default_product_rules

    result = UniversalSemanticMappingEngine().map_record(
        provider="example_ecommerce",
        entity_type="product",
        source_record={
            "id": 1001,
            "name": "  Universal Widget ",
            "sku": "SKU-1001",
        },
        source_record_id="1001",
        rules=[
            rule("example_ecommerce", "product", "name", "product.name", ("trim",)),
            rule("example_ecommerce", "product", "sku", "product.sku", ("trim",)),
        ],
    )
    assert result.status == "ready"
    assert result.canonical["product"]["name"] == "Universal Widget"
    assert result.canonical["product"]["sku"] == "SKU-1001"
    assert result.canonical["identifiers"] == {}
    assert result.canonical["entity_type"] == "product"
    assert result.writes_performed == 0