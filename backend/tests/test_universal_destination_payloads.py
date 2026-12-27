from types import SimpleNamespace

import pytest

from app.services.universal_destination_payloads import (
    UniversalDestinationPayloadError,
    build_universal_destination_payload_preview,
)


def _rule(rule_id, canonical_path, target_path, *, approved=True, transforms=None):
    return SimpleNamespace(
        id=rule_id,
        canonical_path=canonical_path,
        target_path=target_path,
        approved=approved,
        approval_status="approved" if approved else "pending",
        transforms_json=list(transforms or []),
        value_map_json=None,
    )


def _contact():
    return {
        "entity_type": "contact",
        "schema_version": "1.0.0",
        "source": {"provider": "crm_alpha", "record_id": "contact-001"},
        "identifiers": {},
        "attributes": {
            "first_name": "Tayyab",
            "last_name": "Nadeem",
            "email": "tayyab@example.com",
            "phone": "+923001234567",
        },
    }


def _schema():
    return {
        "contract_id": "crm_beta.contact.v1",
        "version": "1.0.0",
        "entity_type": "contact",
        "fields": {
            "givenName": {"type": "string", "required": True},
            "emailAddress": {"type": "email", "required": True},
            "mobile": {"type": "string", "required": False},
        },
        "required_fields": ["givenName", "emailAddress"],
    }


def test_universal_destination_preview_maps_contact_using_approved_rules():
    result = build_universal_destination_payload_preview(
        provider="crm_beta",
        entity_type="contact",
        canonical=_contact(),
        target_schema=_schema(),
        rules=[
            _rule("r1", "attributes.first_name", "givenName"),
            _rule("r2", "attributes.email", "emailAddress"),
            _rule("r3", "attributes.phone", "mobile"),
        ],
    )

    assert result["status"] == "ready_for_review"
    assert result["payload"] == {
        "givenName": "Tayyab",
        "emailAddress": "tayyab@example.com",
        "mobile": "+923001234567",
    }
    assert result["applied_rule_ids"] == ["r1", "r2", "r3"]
    assert result["entity_type"] == "contact"
    assert result["writes_performed"] == 0
    assert result["execution_enabled"] is False
    assert result["writable"] is False
    assert result["target_schema_origin"] == "workspace_supplied_preview_schema_unverified"


def test_pending_rule_does_not_populate_required_target_field():
    result = build_universal_destination_payload_preview(
        provider="crm_beta",
        entity_type="contact",
        canonical=_contact(),
        target_schema=_schema(),
        rules=[_rule("r1", "attributes.email", "emailAddress", approved=False)],
    )

    codes = {issue["code"] for issue in result["issues"]}
    assert result["status"] == "needs_review"
    assert result["payload"] == {}
    assert "DESTINATION_RULE_NOT_APPROVED" in codes
    assert "REQUIRED_DESTINATION_FIELD_MISSING" in codes
    assert result["writes_performed"] == 0


def test_product_path_cannot_be_used_in_contact_destination_mapping():
    result = build_universal_destination_payload_preview(
        provider="crm_beta",
        entity_type="contact",
        canonical=_contact(),
        target_schema=_schema(),
        rules=[_rule("r1", "product.sku", "givenName")],
    )

    assert result["status"] == "needs_review"
    assert result["payload"] == {}
    assert result["issues"][0]["code"] == "CANONICAL_PATH_NOT_ALLOWED"


def test_canonical_entity_must_match_requested_entity():
    record = _contact()
    record["entity_type"] = "company"

    with pytest.raises(UniversalDestinationPayloadError, match="entity_type"):
        build_universal_destination_payload_preview(
            provider="crm_beta",
            entity_type="contact",
            canonical=record,
            target_schema=_schema(),
            rules=[],
        )


def test_destination_path_must_exist_in_supplied_target_schema():
    result = build_universal_destination_payload_preview(
        provider="crm_beta",
        entity_type="contact",
        canonical=_contact(),
        target_schema=_schema(),
        rules=[_rule("r1", "attributes.email", "adminAccessToken")],
    )

    assert result["status"] == "needs_review"
    assert result["payload"] == {}
    assert result["issues"][0]["code"] == "DESTINATION_PATH_NOT_IN_SCHEMA"


def test_email_validation_blocks_invalid_source_value():
    record = _contact()
    record["attributes"]["email"] = "not-an-email"

    result = build_universal_destination_payload_preview(
        provider="crm_beta",
        entity_type="contact",
        canonical=record,
        target_schema=_schema(),
        rules=[_rule("r1", "attributes.email", "emailAddress")],
    )

    assert result["status"] == "needs_review"
    assert "emailAddress" not in result["payload"]
    assert "DESTINATION_MAPPING_INVALID" in {issue["code"] for issue in result["issues"]}


def test_decimal_text_requires_explicit_to_decimal_transform():
    record = {
        "entity_type": "inventory_balance",
        "schema_version": "1.0.0",
        "source": {"provider": "erp_alpha", "record_id": "stock-001"},
        "identifiers": {},
        "attributes": {"on_hand_quantity": "12.50"},
    }
    schema = {
        "contract_id": "wms_beta.inventory.v1",
        "version": "1.0.0",
        "entity_type": "inventory_balance",
        "fields": {"onHand": {"type": "decimal", "required": True}},
        "required_fields": ["onHand"],
    }

    blocked = build_universal_destination_payload_preview(
        provider="wms_beta",
        entity_type="inventory_balance",
        canonical=record,
        target_schema=schema,
        rules=[_rule("r1", "attributes.on_hand_quantity", "onHand")],
    )
    allowed = build_universal_destination_payload_preview(
        provider="wms_beta",
        entity_type="inventory_balance",
        canonical=record,
        target_schema=schema,
        rules=[_rule("r2", "attributes.on_hand_quantity", "onHand", transforms=["to_decimal"])],
    )

    assert blocked["status"] == "needs_review"
    assert "DESTINATION_MAPPING_INVALID" in {issue["code"] for issue in blocked["issues"]}
    assert allowed["status"] == "ready_for_review"
    assert allowed["payload"]["onHand"] == "12.50"


def test_required_schema_fields_must_be_unique_and_present():
    invalid_schema = {
        "contract_id": "crm_beta.contact.v1",
        "version": "1.0.0",
        "fields": {"emailAddress": {"type": "email"}},
        "required_fields": ["emailAddress", "emailAddress"],
    }

    with pytest.raises(UniversalDestinationPayloadError, match="unique"):
        build_universal_destination_payload_preview(
            provider="crm_beta",
            entity_type="contact",
            canonical=_contact(),
            target_schema=invalid_schema,
            rules=[],
        )