[Reading 11 lines from start (total: 11 lines, 0 remaining)]

import asyncio,json
from app.config import get_settings
from app.connectors.shopify import ShopifyConnector
async def main():
 c=ShopifyConnector(get_settings())
 q='query { t:__type(name:"ProductUpdateInput") { inputFields { name type { kind name ofType { kind name } } } } m:__type(name:"Mutation") { fields { name args { name type { kind name ofType { kind name } } } } } }'
 data=await c.graphql(q)
 print(json.dumps(data["t"]))
 for f in data["m"]["fields"]:
  if f["name"]=="productUpdate": print(json.dumps(f))
asyncio.run(main())
