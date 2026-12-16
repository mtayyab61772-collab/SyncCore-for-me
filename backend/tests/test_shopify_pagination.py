[Reading 118 lines from start (total: 118 lines, 0 remaining)]

import pytest

from app.config import Settings
from app.connectors.shopify import ShopifyAPIError, ShopifyConnector


@pytest.mark.asyncio
async def test_get_all_products_follows_cursor_pages(monkeypatch):
    connector = ShopifyConnector(Settings(_env_file=None))
    calls = []

    async def fake_get_products(self, first=25, after=None):
        calls.append((first, after))
        if after is None:
            return {
                "items": [{"external_id": "p-1"}, {"external_id": "p-2"}],
                "has_next_page": True,
                "end_cursor": "cursor-2",
            }
        return {
            "items": [{"external_id": "p-3"}],
            "has_next_page": False,
            "end_cursor": "cursor-3",
        }

    monkeypatch.setattr(ShopifyConnector, "get_products", fake_get_products)
    result = await connector.get_all_products(page_size=2, max_products=10)

    assert [item["external_id"] for item in result["items"]] == ["p-1", "p-2", "p-3"]
    assert result["count"] == 3
    assert result["has_next_page"] is False
    assert calls == [(2, None), (2, "cursor-2")]


@pytest.mark.asyncio
async def test_get_all_products_stops_at_requested_safety_cap(monkeypatch):
    connector = ShopifyConnector(Settings(_env_file=None))
    calls = []

    async def fake_get_products(self, first=25, after=None):
        calls.append((first, after))
        return {
            "items": [{"external_id": f"p-{len(calls)}"}],
            "has_next_page": True,
            "end_cursor": f"cursor-{len(calls)}",
        }

    monkeypatch.setattr(ShopifyConnector, "get_products", fake_get_products)
    result = await connector.get_all_products(page_size=1, max_products=2)

    assert result["count"] == 2
    assert result["has_next_page"] is True
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_get_all_products_rejects_repeated_cursor(monkeypatch):
    connector = ShopifyConnector(Settings(_env_file=None))

    async def fake_get_products(self, first=25, after=None):
        return {
            "items": [{"external_id": "p-1"}],
            "has_next_page": True,
            "end_cursor": "same-cursor",
        }

    monkeypatch.setattr(ShopifyConnector, "get_products", fake_get_products)
    with pytest.raises(ShopifyAPIError, match="repeated cursor"):
        await connector.get_all_products(page_size=1, max_products=3)

@pytest.mark.asyncio
async def test_get_products_reports_variant_pagination(monkeypatch):
    connector = ShopifyConnector(Settings(_env_file=None))
    observed = {}

    async def fake_graphql(self, query, variables=None):
        observed["query_has_variant_cursor"] = "pageInfo { hasNextPage }" in query
        observed["query_requests_250_variants"] = "variants(first: 250)" in query
        observed["query_avoids_inventory_scope_fields"] = (
            "totalInventory" not in query and "inventoryQuantity" not in query
        )
        observed["variables"] = variables
        return {
            "products": {
                "edges": [{
                    "node": {
                        "id": "gid://shopify/Product/1",
                        "title": "Sample product",
                        "handle": "sample-product",
                        "status": "ACTIVE",
                        "vendor": "NEXAFAB Demo",
                        "variants": {
                            "edges": [{
                                "node": {
                                    "id": "gid://shopify/ProductVariant/2",
                                    "title": "Default Title",
                                    "sku": "SAMPLE-1",
                                    "price": "20.00",
                                }
                            }],
                            "pageInfo": {"hasNextPage": True},
                        },
                    }
                }],
                "pageInfo": {"hasNextPage": False, "endCursor": "product-cursor"},
            }
        }

    monkeypatch.setattr(ShopifyConnector, "graphql", fake_graphql)
    result = await connector.get_products(first=25)

    assert result["count"] == 1
    assert result["items"][0]["variants_has_next_page"] is True
    assert result["items"][0]["variants"][0]["sku"] == "SAMPLE-1"
    assert observed["query_has_variant_cursor"] is True
    assert observed["query_requests_250_variants"] is True
    assert observed["query_avoids_inventory_scope_fields"] is True
    assert observed["variables"] == {"first": 25, "after": None}
