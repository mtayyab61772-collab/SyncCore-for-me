from types import SimpleNamespace

import pytest

from app.config import Settings
from app.services.shopify_write_adapter import (
    ShopifyProductWriteAdapter,
    ShopifyWriteBlocked,
    build_shopify_product_update_fields,
)


PRODUCT_ID = "gid://shopify/Product/123456789"


class FakeShopifyConnector:
    def __init__(self, *, scopes=None, updated_at="2026-12-19T10:00:00Z"):
        self.scopes = scopes or ["read_products", "write_products"]
        self.settings = SimpleNamespace(shopify_shop_domain="demo.myshopify.com")
        self.updated_at = updated_at
        self.product = {"title": "Old title", "vendor": "Old vendor", "descriptionHtml": "<p>Old</p>"}
        self.writes = []
        self.read_count = 0

    async def get_shop_and_scopes(self):
        return {"shop": {"domain": "demo.myshopify.com"}, "granted_scopes": self.scopes}

    async def get_product_for_update(self, product_id):
        self.read_count += 1
        return {"id": product_id, "updatedAt": self.updated_at, **self.product}

    async def update_product_fields(self, product_id, fields):
        self.writes.append((product_id, fields))
        self.product.update(fields)
        self.updated_at = "2026-12-19T10:01:00Z"
        return {"id": product_id, "updated_at": self.updated_at}


@pytest.mark.asyncio
async def test_shopify_adapter_default_off_blocks_before_provider_calls():
    connector = FakeShopifyConnector()
    adapter = ShopifyProductWriteAdapter(connector, Settings(shopify_write_enabled=False))
    with pytest.raises(ShopifyWriteBlocked, match="disabled"):
        await adapter.update_product(
            product_id=PRODUCT_ID, staging_payload={"title": "New title"},
            expected_updated_at="2026-12-19T10:00:00Z",
        )
    assert connector.writes == []


def test_staging_payload_translation_allows_only_product_level_fields():
    assert build_shopify_product_update_fields({
        "title": "Updated name", "vendor": "NEXAFAB"
    }) == {"title": "Updated name", "vendor": "NEXAFAB"}
    with pytest.raises(ShopifyWriteBlocked, match="variant"):
        build_shopify_product_update_fields({"variants": [{"price": "10.00"}]})
    with pytest.raises(ShopifyWriteBlocked, match="unknown"):
        build_shopify_product_update_fields({"status": "ACTIVE"})


@pytest.mark.asyncio
async def test_shopify_adapter_requires_write_products_scope():
    connector = FakeShopifyConnector(scopes=["read_products"])
    adapter = ShopifyProductWriteAdapter(connector, Settings(shopify_write_enabled=True))
    with pytest.raises(ShopifyWriteBlocked, match="write_products"):
        await adapter.update_product(
            product_id=PRODUCT_ID, staging_payload={"title": "New title"},
            expected_updated_at="2026-12-19T10:00:00Z",
        )
    assert connector.writes == []


@pytest.mark.asyncio
async def test_shopify_adapter_rejects_stale_target_snapshot():
    connector = FakeShopifyConnector(updated_at="2026-12-19T10:02:00Z")
    adapter = ShopifyProductWriteAdapter(connector, Settings(shopify_write_enabled=True))
    with pytest.raises(ShopifyWriteBlocked, match="changed after"):
        await adapter.update_product(
            product_id=PRODUCT_ID, staging_payload={"title": "New title"},
            expected_updated_at="2026-12-19T10:00:00Z",
        )
    assert connector.writes == []


@pytest.mark.asyncio
async def test_shopify_adapter_updates_only_allowlisted_fields_when_explicitly_enabled():
    connector = FakeShopifyConnector()
    adapter = ShopifyProductWriteAdapter(connector, Settings(shopify_write_enabled=True))
    result = await adapter.update_product(
        product_id=PRODUCT_ID,
        staging_payload={"title": "Updated product", "descriptionHtml": "<p>Details</p>"},
        expected_updated_at="2026-12-19T10:00:00Z",
    )
    assert result["status"] == "succeeded"
    assert result["provider_write_performed"] is True
    assert connector.writes == [(PRODUCT_ID, {"title": "Updated product", "descriptionHtml": "<p>Details</p>"})]

@pytest.mark.asyncio
async def test_shopify_adapter_requires_readback_match_before_reporting_success():
    connector = FakeShopifyConnector()
    adapter = ShopifyProductWriteAdapter(connector, Settings(shopify_write_enabled=True))
    result = await adapter.update_product(
        product_id=PRODUCT_ID, staging_payload={"title": "Verified title"},
        expected_updated_at="2026-12-19T10:00:00Z",
    )
    assert result["status"] == "succeeded"
    assert result["reconciliation_status"] == "verified"
    assert result["mismatched_fields"] == []
    assert connector.read_count == 2


@pytest.mark.asyncio
async def test_shopify_adapter_reports_reconciliation_when_readback_differs():
    class MismatchConnector(FakeShopifyConnector):
        async def get_product_for_update(self, product_id):
            result = await super().get_product_for_update(product_id)
            if self.read_count > 1:
                result["title"] = "Unexpected value"
            return result

    connector = MismatchConnector()
    adapter = ShopifyProductWriteAdapter(connector, Settings(shopify_write_enabled=True))
    result = await adapter.update_product(
        product_id=PRODUCT_ID, staging_payload={"title": "Approved title"},
        expected_updated_at="2026-12-19T10:00:00Z",
    )
    assert result["status"] == "reconciliation_required"
    assert result["reason_code"] == "POST_WRITE_VALUE_MISMATCH"
    assert result["mismatched_fields"] == ["title"]