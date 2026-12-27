# Phase 1 — Event processing and destination provider-safe handling

The Phase 1 worker validates, tracks, retries and archives source provider/test events. It does not create or update destination provider products, inventory records, Sales Orders, customers or source provider inventory.

source provider product webhooks can be received, signature-verified, persisted and delivered to the event pipeline. Until an authorized destination provider tenant and a write-capable destination provider API workflow are configured, product events are recorded as `awaiting_destination provider_write_enablement`. No destination provider write is attempted.

The shared destination provider Business Accelerator Hub sandbox is read-only. Keep both `SYNC_WRITE_ENABLED=false` and `destination provider_WRITE_ENABLED=false`. Do not change these settings to bypass the connector's read-only capability.

No database volumes or audit history should be deleted as part of this phase.