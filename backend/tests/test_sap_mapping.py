from app.semantic_mapping.rules import MappingRule
from app.services.sync_planner import map_product_records


def test_sap_product_identifier_is_used_only_when_explicitly_mapped():
    rules = [
        MappingRule(
            rule_id="sap-product-id-explicit-v1",
            provider="sap_s4hana",
            source_path="Product",
            concept_id="product.sku",
            transforms=("trim",),
            approved=True,
        ),
        MappingRule(
            rule_id="sap-product-name-v1",
            provider="sap_s4hana",
            source_path="ProductDescription",
            concept_id="product.name",
            transforms=("trim",),
            approved=True,
        ),
    ]
    records = [{
        "Product": "MAT-1000",
        "ProductDescription": "Industrial pump",
    }]

    mapped = map_product_records("sap_s4hana", records, rules)

    assert mapped[0][1].status == "ready"
    assert mapped[0][2] == "MAT-1000"
    assert mapped[0][1].canonical.product.name == "Industrial pump"


def test_sap_product_id_is_not_assumed_to_be_a_sku():
    records = [{
        "Product": "MAT-1000",
        "ProductDescription": "Industrial pump",
    }]

    mapped = map_product_records("sap_s4hana", records, [])

    assert mapped[0][2] is None
    assert mapped[0][1].canonical.product.sku is None
    assert mapped[0][1].status == "needs_review"
