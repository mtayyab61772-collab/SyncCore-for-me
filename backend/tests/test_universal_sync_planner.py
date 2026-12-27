import pytest

from app.semantic_mapping.rules import MappingRule
from app.services.universal_sync_planner import build_universal_sync_plan


def _rule(provider, entity, source, concept, transforms=()):
    return MappingRule(
        rule_id=f"{provider}-{entity}-{source}",
        provider=provider,
        entity_type=entity,
        source_path=source,
        concept_id=concept,
        transforms=transforms,
        approved=True,
    )


def test_contact_plan_matches_exact_email_as_review_only_candidate():
    plan = build_universal_sync_plan(
        entity_type="contact",
        source_provider="example_crm_source",
        target_provider="example_erp",
        source_records=[{
            "id": "hs-1",
            "properties": {"email": "ADA@example.com", "firstname": "Ada", "lastname": "Lovelace"},
        }],
        target_records=[{
            "external_id": "CRM-1", "email_id": "ada@example.com",
            "first_name": "Ada", "last_name": "Lovelace",
        }],
        source_rules=[
            _rule("example_crm_source", "contact", "properties.email", "contact.email"),
            _rule("example_crm_source", "contact", "properties.firstname", "contact.first_name"),
            _rule("example_crm_source", "contact", "properties.lastname", "contact.last_name"),
        ],
        target_rules=[
            _rule("example_erp", "contact", "email_id", "contact.email"),
            _rule("example_erp", "contact", "first_name", "contact.first_name"),
            _rule("example_erp", "contact", "last_name", "contact.last_name"),
        ],
        source_sample_complete=True,
        target_sample_complete=True,
    )
    assert plan["status"] == "needs_review"
    assert plan["items"][0]["identity_status"] == "identity_candidate_requires_review"
    assert plan["items"][0]["matched_by"] == ["attributes.email"]
    assert plan["items"][0]["source_record_id"] == "hs-1"
    assert plan["items"][0]["target_record_id"] == "CRM-1"
    assert plan["items"][0]["requires_human_review"] is True
    assert plan["summary"]["identity_candidates_matched"] == 1
    assert plan["writes_performed"] == 0
    assert plan["execution_enabled"] is False


def test_universal_plan_refuses_duplicate_identity_candidates():
    plan = build_universal_sync_plan(
        entity_type="company",
        source_provider="example_crm_source",
        target_provider="example_erp",
        source_records=[{"id": "hs-1", "domain": "example.com"}],
        target_records=[
            {"name": "C-1", "domain": "example.com"},
            {"name": "C-2", "domain": "EXAMPLE.COM"},
        ],
        source_rules=[_rule("example_crm_source", "company", "domain", "company.domain")],
        target_rules=[_rule("example_erp", "company", "domain", "company.domain")],
        source_sample_complete=True,
        target_sample_complete=True,
    )
    assert plan["items"][0]["identity_status"] == "duplicate_target_identity_candidate"
    assert plan["items"][0]["target_record_id"] is None
    assert plan["summary"]["identity_candidates_matched"] == 0


def test_universal_plan_never_matches_company_name_or_provider_record_id():
    plan = build_universal_sync_plan(
        entity_type="company",
        source_provider="example_crm_source",
        target_provider="example_erp",
        source_records=[{"id": "same-id", "name": "Example Ltd"}],
        target_records=[{"name": "same-id", "company_name": "Example Ltd"}],
        source_rules=[_rule("example_crm_source", "company", "name", "company.name")],
        target_rules=[_rule("example_erp", "company", "company_name", "company.name")],
        source_sample_complete=True,
        target_sample_complete=True,
    )
    assert plan["items"][0]["identity_status"] == "identity_candidate_missing"
    assert plan["items"][0]["target_record_id"] is None
    assert plan["summary"]["identity_candidates_matched"] == 0


def test_universal_plan_marks_incomplete_sample_matches_as_unverified():
    plan = build_universal_sync_plan(
        entity_type="contact",
        source_provider="example_crm_source",
        target_provider="example_erp",
        source_records=[{"id": "hs-1", "email": "ada@example.com"}],
        target_records=[{"external_id": "CRM-1", "email_id": "ada@example.com"}],
        source_rules=[_rule("example_crm_source", "contact", "email", "contact.email")],
        target_rules=[_rule("example_erp", "contact", "email_id", "contact.email")],
        source_sample_complete=False,
        target_sample_complete=True,
    )
    assert plan["items"][0]["identity_status"] == "source_sample_incomplete_match_candidate"
    assert plan["items"][0]["target_record_id"] == "CRM-1"
    assert plan["items"][0]["requires_human_review"] is True
    assert plan["status"] == "needs_review"


def test_product_identity_uses_sku_not_vendor_specific_identifiers():
    plan = build_universal_sync_plan(
        entity_type="product",
        source_provider="example_ecommerce",
        target_provider="example_erp",
        source_records=[{"id": 100, "name": "Widget", "sku": "SKU-100"}],
        target_records=[{"name": "ITEM-100", "item_code": "SKU-100"}],
        source_rules=[
            _rule("example_ecommerce", "product", "name", "product.name"),
            _rule("example_ecommerce", "product", "sku", "product.sku"),
        ],
        target_rules=[
            _rule("example_erp", "product", "item_name", "product.name"),
            _rule("example_erp", "product", "item_code", "product.sku"),
        ],
        source_sample_complete=True,
        target_sample_complete=True,
    )
    assert plan["identity_fields"] == ["product.sku"]
    assert plan["items"][0]["identity_status"] == "identity_candidate_requires_review"
    assert plan["items"][0]["matched_by"] == ["product.sku"]
    assert plan["writes_performed"] == 0



def test_example_crm_target_contact_plan_preserves_uppercase_provider_id_and_matches_only_email():
    from app.services.provider_entity_capabilities import common_sync_entities

    plan = build_universal_sync_plan(
        entity_type="contact",
        source_provider="example_crm_target",
        target_provider="example_crm_source",
        source_records=[{
            "id": "003xx000004TmiQAAS",
            "Email": "ADA@example.com",
            "FirstName": "Ada",
            "LastName": "Lovelace",
        }],
        target_records=[{
            "id": "1000001",
            "properties": {
                "email": "ada@example.com",
                "firstname": "Ada",
                "lastname": "Lovelace",
            },
        }],
        source_rules=[
            _rule("example_crm_target", "contact", "Email", "contact.email"),
            _rule("example_crm_target", "contact", "FirstName", "contact.first_name"),
            _rule("example_crm_target", "contact", "LastName", "contact.last_name"),
        ],
        target_rules=[
            _rule("example_crm_source", "contact", "properties.email", "contact.email"),
            _rule("example_crm_source", "contact", "properties.firstname", "contact.first_name"),
            _rule("example_crm_source", "contact", "properties.lastname", "contact.last_name"),
        ],
        source_sample_complete=True,
        target_sample_complete=True,
    )
    assert plan["items"][0]["source_record_id"] == "003xx000004TmiQAAS"
    assert plan["items"][0]["target_record_id"] == "1000001"
    assert plan["items"][0]["matched_by"] == ["attributes.email"]
    assert plan["items"][0]["identity_status"] == "identity_candidate_requires_review"
    assert plan["writes_performed"] == 0
    assert plan["execution_enabled"] is False
    assert common_sync_entities(("contact", "company"), ("contact",)) == ("contact",)