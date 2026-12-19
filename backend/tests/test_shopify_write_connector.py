from unittest.mock import AsyncMock

import pytest

from app.config import Settings
from app.connectors.shopify import ShopifyAPIError, ShopifyConnector


PRODUCT_ID = "gid://shopify/Product/987654321"


@pytest.mark.asyncio
async def test_shopify_product_update_uses_2026_10_identifier_argument():
    connector = ShopifyConnector(Settings(
        shopify_shop_domain="demo.myshopify.com",
        shopify_client_id="test-client",
        shopify_client_secret="test-secret",
    ))
    connector.graphql = AsyncMock(return_value={
        "productUpdate": {
            "product": {
                "id": PRODUCT_ID, "title": "Updated", "vendor": "Vendor",
                "descriptionHtml": "<p>Updated</p>", "updatedAt": "2026-12-19T10:01:00Z",
            },
            "userErrors": [],
        }
    })
    result = await connector.update_product_fields(PRODUCT_ID, {"title": "Updated"})
    assert result["id"] == PRODUCT_ID
    call = connector.graphql.await_args
    assert "productUpdate(identifier: $identifier, product: $product)" in call.args[0]
    assert call.args[1] == {
        "identifier": {"id": PRODUCT_ID}, "product": {"title": "Updated"}
    }


@pytest.mark.asyncio
async def test_shopify_product_update_rejects_variant_fields_before_graphql():
    connector = ShopifyConnector(Settings())
    connector.graphql = AsyncMock()
    with pytest.raises(ShopifyAPIError, match="unsupported fields"):
        await connector.update_product_fields(PRODUCT_ID, {"variants": [{"price": "5.00"}]})
    connector.graphql.assert_not_awaited()


@pytest.mark.asyncio
async def test_shopify_product_update_sanitizes_user_errors():
    connector = ShopifyConnector(Settings())
    connector.graphql = AsyncMock(return_value={
        "productUpdate": {"product": None, "userErrors": [
            {"field": ["title"], "message": "Sensitive provider detail"}
        ]}
    })
    with pytest.raises(ShopifyAPIError) as error:
        await connector.update_product_fields(PRODUCT_ID, {"title": "Updated"})
    assert "title" in str(error.value)
    assert "Sensitive provider detail" not in str(error.value)


@pytest.mark.asyncio
async def test_shopify_product_preflight_requires_matching_product_gid():
    connector = ShopifyConnector(Settings())
    connector.graphql = AsyncMock(return_value={"node": {"id": "gid://shopify/Product/other"}})
    with pytest.raises(ShopifyAPIError, match="identity"):
        await connector.get_product_for_update(PRODUCT_ID)