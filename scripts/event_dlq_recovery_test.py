[Reading 15 lines from start (total: 15 lines, 0 remaining)]

import urllib.request,json,time
base="http://127.0.0.1:8001"
event_id="3d8a665c-59ca-4b73-8d28-67446626ea61"
req=urllib.request.Request(base+"/api/v1/events/"+event_id+"/retry",data=b"{}",headers={"Content-Type":"application/json"},method="POST")
try:
 with urllib.request.urlopen(req,timeout=15) as r: accepted=json.loads(r.read().decode())
 print("recovery_accepted",json.dumps({"accepted":accepted.get("accepted"),"status":accepted.get("event",{}).get("status"),"event_id":event_id}))
 final=None
 for _ in range(20):
  with urllib.request.urlopen(base+"/api/v1/events?limit=50",timeout=10) as r: rows=json.loads(r.read().decode()).get("events",[])
  final=next((x for x in rows if x.get("id")==event_id),None)
  if final and final.get("status")=="pipeline_processed": break
  time.sleep(.5)
 print("recovery_verified",json.dumps({"status":final.get("status") if final else None,"attempts":final.get("attempts") if final else None,"last_error":final.get("last_error") if final else None,"recovered_at":final.get("recovered_at") if final else None}))
except Exception as e: print("recovery_error",type(e).__name__,str(e)[:300])
