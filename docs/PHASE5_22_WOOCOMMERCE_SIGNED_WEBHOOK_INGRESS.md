# Phase 5.22 — Signed WooCommerce webhook ingress

Date: 24 December 2026

## Objective

Add provider-native WooCommerce webhook authentication for workspace connections and feed verified deliveries into the existing IntegrationEvent + transactional outbox + RabbitMQ + normalized event routing pipeline.

## Implementation

- Added `WooCommerceWebhookAdapter`, implementing the existing `WebhookIngestionConnector` contract.
- Uses the connection's workspace-owned encrypted credential record and a dedicated `webhook_secret`.
- Verifies `X-WC-Webhook-Signature` as Base64 HMAC-SHA256 over the exact raw request bytes, using constant-time comparison.
- Validates `X-WC-Webhook-Source` against the exact configured HTTPS WooCommerce base URL (host and configured path), with no credentials, query or fragment.
- Requires the connection to be verified/connected and the store URL host to match the connection account ID.
- Public receiver: `POST /api/v1/webhooks/woocommerce/{connection_id}`. The connection UUID selects a single workspace-scoped credential record; the HMAC signature and source binding authenticate the provider delivery.
- Enforces a 1 MiB limit while streaming the body, validates JSON object shape and record ID, and accepts only Product created/updated and Order created/updated topics.
- Maps WooCommerce `order.*` topics to canonical `sales_order.*` event types. Product events use canonical `product.*`.
- Uses the WooCommerce delivery ID as the stable per-connection idempotency identity. Repeated identical deliveries return duplicate success; reuse with altered record/topic/version data returns conflict rather than creating a second event.
- Commits the `IntegrationEvent` and outbox row in one database transaction. Existing RabbitMQ outbox relay and event worker process the normalized event.
- Persists only record ID, topic, source version and envelope metadata. The full raw request (including billing/contact/order lines) is not copied into the event or outbox. The planner re-reads current provider data through the existing read-only adapter.
- Added an optional WooCommerce webhook secret input to the workspace credential UI. Secret is stored in the existing encrypted secret store; no database migration or plaintext credential column was added.
- During ordinary WooCommerce API key rotation, an omitted webhook secret is preserved. A newly supplied secret replaces it. Revoking all credentials removes it with the rest of the connection secrets.
- Dashboard displays the connection-specific Delivery URL and supported topics.

## Store setup

For a verified WooCommerce workspace connection:

1. In the WooCommerce admin, open **Settings → Advanced → Webhooks** and add a webhook.
2. Set the Delivery URL shown in SyncCore for that connection:
   `https://<your-synccore-api-host>/api/v1/webhooks/woocommerce/<connection-uuid>`
3. Select one supported topic: Product created, Product updated, Order created or Order updated.
4. Set the webhook Secret to the same value entered in SyncCore's optional **WooCommerce webhook secret** credential field.
5. Save the secret in SyncCore's encrypted credential vault, re-verify the read connection, then enable the WooCommerce webhook in the store.

The endpoint must be reachable from the WooCommerce server over HTTPS. SyncCore does not automatically create the webhook in the WooCommerce admin.

## Security and delivery behavior

- Missing webhook secret: HTTP 503.
- Connection missing/unverified: HTTP 404/409.
- Invalid HMAC or source host/path mismatch: HTTP 401.
- Invalid JSON, unknown topic or invalid record ID: HTTP 400.
- Request larger than 1 MiB: HTTP 413.
- Same delivery ID and same normalized metadata: HTTP 202 with `duplicate=true`.
- Same delivery ID with conflicting event metadata: HTTP 409.
- Durable database/outbox failure: HTTP 503 so WooCommerce can retry.
- No provider POST/PATCH/DELETE operations are introduced. This endpoint does not activate destination writes or automatic sync.

## Verification

- Adapter tests cover HMAC validation, source URL binding, product/order event normalization, workspace connection context and invalid payload/topic rejection.
- API tests cover valid delivery and atomic IntegrationEvent/outbox persistence, delivery idempotency, conflicting ID reuse, invalid signature, foreign source, body-size cap, missing webhook secret and unverified connection rejection.
- PII-minimization test confirms that order billing email and line-item details are not stored in the event payload.
- Credential-rotation test confirms the webhook secret survives rotation when omitted.
- Full backend suite and frontend build results are recorded in the development status after verification.

## Explicit limits

- Only Product created/updated and Order created/updated are accepted. WooCommerce customer, coupon, refund, inventory, shipment and payment hooks are not enabled by this phase.
- The webhook tells SyncCore that a record changed; the planner re-reads from WooCommerce. It does not trust or replay the entire webhook body.
- This route queues normalized events and preview triggers only. Provider writes remain disabled.
- An operator/store administrator must configure the WooCommerce webhook and a reachable HTTPS callback; local dashboard success does not itself prove an externally hosted callback is reachable.