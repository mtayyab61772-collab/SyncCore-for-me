[Reading 56 lines from start (total: 56 lines, 0 remaining)]

from types import SimpleNamespace

import pytest

from app import main


class FakeShopify:
    async def get_all_products(self, max_products):
        return {
            "count": 1,
            "has_next_page": False,
            "items": [{
                "external_id": "gid://shopify/Product/1",
                "title": "Sample item",
                "status": "ACTIVE",
                "variants": [{"id": "gid://shopify/ProductVariant/2", "sku": "21", "price": "10.00"}],
            }],
        }


class FakeSAP:
    async def get_collection(self, resource, top=10):
        assert resource == "products"
        return {
            "count": 2,
            "items": [
                {"Product": "21", "ProductType": "SERV", "ProductGroup": "P001", "BaseUnit": "H"},
                {"Product": "68", "ProductType": "MAT", "ProductGroup": "", "BaseUnit": "KG"},
            ],
        }


@pytest.mark.asyncio
async def test_sap_preview_matches_only_exact_sap_product_identifier(monkeypatch):
    monkeypatch.setattr(main, "settings", SimpleNamespace(sap_is_configured=True))
    monkeypatch.setattr(main, "shopify", FakeShopify())
    monkeypatch.setattr(main, "sap", FakeSAP())
    result = await main.build_sap_product_preview(100)
    variant = result["items"][0]["variants"][0]
    assert result["target"] == "SAP S/4HANA Cloud"
    assert result["writes_supported"] is False
    assert result["writes_performed"] == 0
    assert variant["sap_product_match"]["product_id"] == "21"
    assert variant["proposed_action"] == "link_candidate_review"


@pytest.mark.asyncio
async def test_sap_preview_does_not_assume_sku_matches_product_id(monkeypatch):
    monkeypatch.setattr(main, "settings", SimpleNamespace(sap_is_configured=True))
    monkeypatch.setattr(main, "shopify", FakeShopify())
    monkeypatch.setattr(main, "sap", FakeSAP())
    result = await main.build_sap_product_preview(100)
    variant = result["items"][0]["variants"][0]
    assert variant["sap_product_match"]["match_method"] == "exact_sap_product_id"
    assert result["sap_lookup"]["exact_identifier_matches"] == 1
