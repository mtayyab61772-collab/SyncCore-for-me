[Reading 27 lines from start (total: 27 lines, 0 remaining)]

import urllib.request, json, datetime, statistics, time

base = "http://127.0.0.1:8001"
event_id = "ad9fc2e0-fcd5-4bd0-b3ee-f624b19b3cfb"
with urllib.request.urlopen(base + "/api/v1/events?limit=50", timeout=10) as response:
    rows = json.loads(response.read().decode()).get("events", [])
event = next((row for row in rows if row.get("id") == event_id), None)
latency_ms = None
if event and event.get("received_at") and event.get("processed_at"):
    start = datetime.datetime.fromisoformat(event["received_at"])
    end = datetime.datetime.fromisoformat(event["processed_at"])
    latency_ms = round((end - start).total_seconds() * 1000, 2)

samples = []
for _ in range(8):
    started = time.perf_counter()
    with urllib.request.urlopen(base + "/health", timeout=5) as response:
        response.read()
    samples.append((time.perf_counter() - started) * 1000)

print(json.dumps({
    "test_event_status": event.get("status") if event else None,
    "event_receive_to_pipeline_processed_ms": latency_ms,
    "health_http_ms_samples": [round(value, 2) for value in samples],
    "health_http_median_ms": round(statistics.median(samples), 2),
    "note": "Pipeline-only timing, not a Shopify-to-SAP business synchronization latency measurement.",
}))
