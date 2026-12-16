[Reading 4 lines from start (total: 4 lines, 0 remaining)]

import urllib.request,json
u="http://127.0.0.1:8001/api/v1/events?limit=50"
with urllib.request.urlopen(u,timeout=10) as r: rows=json.loads(r.read().decode()).get("events",[])
print(json.dumps([{"id":x.get("id"),"event_type":x.get("event_type"),"source":x.get("source"),"status":x.get("status"),"attempts":x.get("attempts"),"entity_id":x.get("entity_id")} for x in rows if x.get("status")=="dead_letter"][:10]))
