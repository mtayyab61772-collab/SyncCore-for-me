[Reading 9 lines from start (total: 9 lines, 0 remaining)]

# Phase 1 — Event processing and SAP-safe handling

The Phase 1 worker validates, tracks, retries and archives Shopify/test events. It does not create or update SAP products, inventory records, Sales Orders, customers or Shopify inventory.

Shopify product webhooks can be received, signature-verified, persisted and delivered to the event pipeline. Until an authorized SAP tenant and a write-capable SAP API workflow are configured, product events are recorded as `awaiting_sap_write_enablement`. No SAP write is attempted.

The shared SAP Business Accelerator Hub sandbox is read-only. Keep both `SYNC_WRITE_ENABLED=false` and `SAP_WRITE_ENABLED=false`. Do not change these settings to bypass the connector's read-only capability.

No database volumes or audit history should be deleted as part of this phase.
