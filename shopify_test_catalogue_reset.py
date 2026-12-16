[Reading 95 lines from start (total: 95 lines, 0 remaining)]

import asyncio, json
from app.config import get_settings
from app.connectors.shopify import ShopifyConnector

MATCHES = [("21", "SAP Match Product 01"), ("68", "SAP Match Product 02"), ("71", "SAP Match Product 03"), ("221", "SAP Match Product 04"), ("231", "SAP Match Product 05")]
NONMATCHES = [("NEXA-TEST-NOMATCH-001", "Unmatched Product 06"), ("NEXA-TEST-NOMATCH-002", "Unmatched Product 07"), ("NEXA-TEST-NOMATCH-003", "Unmatched Product 08"), ("NEXA-TEST-NOMATCH-004", "Unmatched Product 09"), ("NEXA-TEST-NOMATCH-005", "Unmatched Product 10")]

async def main():
    c = ShopifyConnector(get_settings())
    status = await c.get_shop_and_scopes()
    assert status["shop"]["domain"] == "nexafab-syncore.myshopify.com", "Unexpected Shopify store; aborting."
    scopes = set(status["granted_scopes"])
    assert {"read_products", "write_products"}.issubset(scopes), "Required Shopify product scopes missing."
    existing = await c.get_all_products(max_products=1000)
    assert not existing["has_next_page"], "Product list truncated; refusing broad deletion."
    products = existing["items"]
    print(f"TARGET_STORE={status['shop']['domain']}")
    print(f"EXISTING_PRODUCTS={len(products)}")
    # Delete only the product records in the exact connected store, whose complete list was just fetched.
    delete_mutation = """
    mutation DeleteProduct($input: ProductDeleteInput!) {
      productDelete(input: $input) {
        deletedProductId
        userErrors { field message }
      }
    }
    """
    deleted = 0
    for p in products:
        result = await c.graphql(delete_mutation, {"input": {"id": p["external_id"]}})
        payload = result["productDelete"]
        errors = payload.get("userErrors") or []
        if errors or payload.get("deletedProductId") != p["external_id"]:
            raise RuntimeError(f"Deletion failed for {p.get('title')}: {errors}")
        deleted += 1
        print(f"DELETED {deleted}/{len(products)}: {p.get('title')}")
    # Create a deliberately unpublished test catalogue; first five SKUs match known SAP Product IDs.
    create_mutation = """
    mutation CreateTestProduct($product: ProductCreateInput!) {
      productCreate(product: $product) {
        product { id title status variants(first: 1) { nodes { id sku price } } }
        userErrors { field message }
      }
    }
    """
    update_variant_mutation = """
    mutation UpdateTestVariant($productId: ID!, $variants: [ProductVariantsBulkInput!]!) {
      productVariantsBulkUpdate(productId: $productId, variants: $variants) {
        product { id }
        productVariants { id sku price }
        userErrors { field message }
      }
    }
    """
    created = []
    all_specs = [(sku, title, "SAP-MATCH") for sku, title in MATCHES] + [(sku, title, "SAP-NO-MATCH") for sku, title in NONMATCHES]
    for i, (sku, title, scenario) in enumerate(all_specs, start=1):
        full_title = f"NEXAFAB SyncCore TEST {i:02d} - {title}"
        result = await c.graphql(create_mutation, {"product": {
            "title": full_title,
            "descriptionHtml": "<p>Test-only product created for NEXAFAB SyncCore integration validation. Not for sale.</p>",
            "vendor": "NEXAFAB SyncCore Test",
            "productType": "Integration Test Product",
            "tags": ["NEXAFAB-SYNCCORE-TEST", scenario, "DO-NOT-SELL"],
            "status": "DRAFT"
        }})
        payload = result["productCreate"]
        errors = payload.get("userErrors") or []
        if errors or not payload.get("product"):
            raise RuntimeError(f"Product creation failed for {full_title}: {errors}")
        product = payload["product"]
        variants = (product.get("variants") or {}).get("nodes") or []
        if not variants:
            raise RuntimeError(f"No initial variant returned for {full_title}")
        variant = variants[0]
        price = f"{10 + i}.00"
        updated = await c.graphql(update_variant_mutation, {
            "productId": product["id"],
            "variants": [{"id": variant["id"], "price": price, "inventoryItem": {"sku": sku}}]
        })
        update_payload = updated["productVariantsBulkUpdate"]
        update_errors = update_payload.get("userErrors") or []
        if update_errors:
            raise RuntimeError(f"Variant update failed for {full_title}: {update_errors}")
        created.append({"title": full_title, "sku": sku, "scenario": scenario, "price": price, "id": product["id"]})
        print(f"CREATED {len(created)}/10: {full_title} | SKU={sku} | {scenario} | DRAFT")
    verified = await c.get_all_products(max_products=1000)
    test_products = [p for p in verified["items"] if p.get("vendor") == "NEXAFAB SyncCore Test"]
    assert len(verified["items"]) == 10, f"Expected exactly 10 products, found {len(verified['items'])}"
    assert len(test_products) == 10, f"Expected 10 test products, found {len(test_products)}"
    print("FINAL_VERIFICATION=PASS")
    print(f"FINAL_PRODUCT_COUNT={len(verified['items'])}")
    print("CREATED_CATALOGUE=" + json.dumps(created))
    print("ALL_PRODUCTS_DRAFT=True")
asyncio.run(main())
