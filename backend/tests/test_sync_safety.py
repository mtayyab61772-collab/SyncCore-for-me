from app.services.sync_safety import build_operation_keys, build_mapping_profile_hash, build_target_snapshot_hash, stable_hash


def _keys(**overrides):
    values = {
        "workspace_id": "workspace-1",
        "source_connection_id": "source-1",
        "target_connection_id": "target-1",
        "source_provider": "shopify",
        "target_provider": "sap_s4hana",
        "entity_type": "product",
        "source_record_id": "shopify-product-1",
        "target_record_id": "sap-product-1",
        "payload_hash": stable_hash({"ProductDescription": "Desk"}),
        "source_snapshot_hash": stable_hash({"sku": "D-1"}),
        "target_snapshot_hash": stable_hash({"sku": "D-1", "name": "Desk"}),
        "mapping_profile_hash": "profile-a",
    }
    values.update(overrides)
    return build_operation_keys(**values)


def test_operation_keys_are_deterministic_and_do_not_depend_on_run_ids():
    first = _keys()
    replay = _keys()
    assert first == replay
    assert len(first[0]) == 64
    assert len(first[1]) == 64


def test_logical_key_stays_stable_when_payload_changes_but_idempotency_key_changes():
    original = _keys()
    changed = _keys(payload_hash=stable_hash({"ProductDescription": "Office Desk"}))
    assert original[0] == changed[0]
    assert original[1] != changed[1]


def test_logical_key_changes_for_a_different_target_connection():
    original = _keys()
    other_target = _keys(target_connection_id="target-2")
    assert original[0] != other_target[0]
    assert original[1] != other_target[1]


def test_mapping_profile_hash_tracks_approval_and_version_changes():
    class Rule:
        def __init__(self, approved, version):
            self.id = "rule-1"
            self.provider = "shopify"
            self.entity_type = "product"
            self.source_path = "title"
            self.concept_id = "product.name"
            self.transforms = ("trim",)
            self.value_map = None
            self.approved = approved
            self.rejected = False
            self.version = version

    base = {
        "source_provider": "shopify",
        "target_provider": "sap_s4hana",
        "contract_id": "synccore.sap.product.v1",
        "contract_version": "1.0.0",
        "source_rules": [Rule(True, "1")],
        "target_rules": [],
        "destination_rules": [],
    }
    first = build_mapping_profile_hash(**base)
    changed = build_mapping_profile_hash(**{**base, "source_rules": [Rule(False, "1")]})
    revised = build_mapping_profile_hash(**{**base, "source_rules": [Rule(True, "2")]})
    assert first != changed
    assert first != revised