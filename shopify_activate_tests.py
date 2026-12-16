[Reading 22 lines from start (total: 22 lines, 0 remaining)]

import asyncio,json
from app.config import get_settings
from app.connectors.shopify import ShopifyConnector
async def main():
 c=ShopifyConnector(get_settings())
 page=await c.get_all_products(max_products=100)
 items=page["items"]
 assert len(items)==10 and all(p.get("vendor")=="NEXAFAB SyncCore Test" for p in items), "Unexpected catalogue; refusing status updates."
 mutation='mutation ActivateTestProduct($product: ProductUpdateInput!) { productUpdate(product: $product) { product { id title status } userErrors { field message } } }'
 for p in items:
  data=await c.graphql(mutation,{"product":{"id":p["external_id"],"status":"ACTIVE"}})
  payload=data["productUpdate"]
  errors=payload.get("userErrors") or []
  if errors or not payload.get("product"): raise RuntimeError(f"Activation failed: {errors}")
  print("ACTIVE "+payload["product"]["title"])
 q='query { products(first:100, sortKey:TITLE) { edges { node { id title status publishedOnCurrentPublication } } pageInfo { hasNextPage } } }'
 check=await c.graphql(q)
 rows=[e["node"] for e in check["products"]["edges"]]
 print("FINAL_STATUS="+json.dumps([{"title":x["title"],"status":x["status"],"published":x["publishedOnCurrentPublication"]} for x in rows]))
 assert len(rows)==10 and all(x["status"]=="ACTIVE" and not x["publishedOnCurrentPublication"] for x in rows), "Active/unpublished verification failed."
 print("ACTIVE_UNPUBLISHED_VERIFICATION=PASS")
asyncio.run(main())
