[Reading 78 lines from start (total: 78 lines, 0 remaining)]

"""Update the title of the one isolated, unpublished SyncCore test product."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from app.config import get_settings  # noqa: E402
from app.connectors.shopify import ShopifyAPIError, ShopifyConnector  # noqa: E402

PRODUCT_ID = "gid://shopify/Product/15492956782815"
HANDLE = "nexafab-synccore-webhook-test-20261107"
SKU = "NEXAFAB-SYNCCORE-TEST-20261107-01"
UPDATED_TITLE = "NEXAFAB SyncCore Automatic Worker Verified 20261107"

QUERY = """
query SyncCoreGetTestProduct($id: ID!) {
  product(id: $id) {
    id title handle status
    variants(first: 5) { edges { node { id sku } } }
  }
}
"""
MUTATION = """
mutation SyncCoreUpdateTestProduct(
  $identifier: ProductUpdateIdentifiers!,
  $product: ProductUpdateInput!
) {
  productUpdate(identifier: $identifier, product: $product) {
    product { id title handle status }
    userErrors { field message }
  }
}
"""


async def main() -> int:
    client = ShopifyConnector(get_settings())
    try:
        data = await client.graphql(QUERY, {"id": PRODUCT_ID})
        product = data.get("product")
        if not product or product.get("handle") != HANDLE or product.get("status") != "ACTIVE":
            raise RuntimeError("The expected active SyncCore test product was not found.")
        variants = [
            edge.get("node") or {}
            for edge in ((product.get("variants") or {}).get("edges") or [])
        ]
        if not any(variant.get("sku") == SKU for variant in variants):
            raise RuntimeError("The expected test SKU is missing; update refused.")

        result = await client.graphql(
            MUTATION,
            {
                "identifier": {"id": PRODUCT_ID},
                "product": {"title": UPDATED_TITLE},
            },
        )
        payload = result.get("productUpdate") or {}
        errors = payload.get("userErrors") or []
        if errors:
            raise RuntimeError("; ".join(error.get("message", "Unknown Shopify error") for error in errors))
        updated = payload.get("product") or {}
        if updated.get("title") != UPDATED_TITLE:
            raise RuntimeError("Shopify did not confirm the test title update.")
        print(f"SHOPIFY_TEST_PRODUCT_ID={updated['id']}")
        print(f"SHOPIFY_TEST_PRODUCT_TITLE={updated['title']}")
        print("WEBHOOK_EXPECTED=products/update")
        return 0
    except (ShopifyAPIError, RuntimeError) as exc:
        print(f"TEST_PRODUCT_UPDATE_FAILED={exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

[executed on device: DESKTOP-4C8LBMF (268e89c4-fa17-4b03-959e-10daa79d4576)]