import json
import urllib.request

BASE = "http://127.0.0.1:8000"
for path in ["/health", "/api/v1/events/status", "/api/v1/write-readiness"]:
    try:
        with urllib.request.urlopen(BASE + path, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
            print(path, response.status, json.dumps(payload, default=str)[:1200])
    except Exception as exc:
        print(path, "ERROR", type(exc).__name__, str(exc))