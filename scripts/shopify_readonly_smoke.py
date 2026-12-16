[Reading 14 lines from start (total: 14 lines, 0 remaining)]

import urllib.request,json
base="http://127.0.0.1:8001"
paths=["/api/v1/shopify/products?first=5","/api/v1/shopify/inventory?first=5","/api/v1/shopify/orders?first=5","/api/v1/shopify/products/mapping-preview?max_products=20"]
for p in paths:
 try:
  with urllib.request.urlopen(base+p,timeout=30) as r: d=json.loads(r.read().decode())
  def count(x):
   if isinstance(x,list): return len(x)
   if isinstance(x,dict):
    for k in ("items","products","orders","inventory_levels","levels","data"):
     if isinstance(x.get(k),list): return len(x[k])
   return None
  print(p,json.dumps({"ok":True,"top_keys":list(d)[:20] if isinstance(d,dict) else type(d).__name__,"record_count":count(d),"count":d.get("count") if isinstance(d,dict) else None,"truncated":d.get("truncated") if isinstance(d,dict) else None,"summary":d.get("summary") if isinstance(d,dict) else None,"notice":d.get("notice") if isinstance(d,dict) else None},default=str))
 except Exception as e: print(p,json.dumps({"ok":False,"error":type(e).__name__,"detail":str(e)[:300]}))
