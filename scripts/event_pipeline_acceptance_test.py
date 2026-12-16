[Reading 16 lines from start (total: 16 lines, 0 remaining)]

import urllib.request,json,time
base="http://127.0.0.1:8001"
body=json.dumps({"event_type":"order.test","entity_id":"ACCEPTANCE-ORDER-PIPELINE","simulate_failure":False}).encode()
req=urllib.request.Request(base+"/api/v1/events/test",data=body,headers={"Content-Type":"application/json"},method="POST")
try:
 with urllib.request.urlopen(req,timeout=15) as r: accepted=json.loads(r.read().decode())
 event_id=accepted["event"]["id"]
 print("published",json.dumps({"accepted":accepted.get("accepted"),"event_id":event_id,"initial_status":accepted["event"].get("status")}))
 final=None
 for _ in range(20):
  with urllib.request.urlopen(base+"/api/v1/events?limit=20",timeout=10) as r: rows=json.loads(r.read().decode()).get("events",[])
  final=next((x for x in rows if x.get("id")==event_id),None)
  if final and final.get("status") in ("pipeline_processed","dead_letter","publish_failed"): break
  time.sleep(0.5)
 print("verified",json.dumps({"found":bool(final),"status":final.get("status") if final else None,"attempts":final.get("attempts") if final else None,"last_error":final.get("last_error") if final else None,"processed_at":final.get("processed_at") if final else None}))
except Exception as e: print("test_error",type(e).__name__,str(e)[:300])
