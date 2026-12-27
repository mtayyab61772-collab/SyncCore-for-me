# Phase 5.23 — HubSpot signature-v3 webhook ingress

Date: 24 December 2026

## Objective

Add native HubSpot webhook ingress for workspace-isolated HubSpot connections and feed authenticated Contact/Company notifications through the existing durable event outbox and read-only event-to-preview pipeline.

## Provider requirements

HubSpot signature v3 uses the app client secret with HMAC-SHA256. The signed source is the HTTP method + absolute request URI + raw UTF-8 request body + timestamp. The timestamp is checked against a five-minute age window, the signature is Base64-encoded, and comparison is constant-time. HubSpot's documented URL canonicalization decodes the listed percent-encoded reserved characters before signature calculation.

For existing legacy private apps, HubSpot documents webhook subscriptions and the private app client secret in the app's settings. HubSpot announced that new legacy private apps can no longer be created as of 26 October 2026; existing legacy apps remain supported. This SyncCore adapter works with an existing HubSpot connection and its app webhook client secret; it does not create a new HubSpot private app.

## Implementation

- Added `HubSpotWebhookAdapter` to validate HubSpot signature v3 and parse bounded batches.
- Added connection-scoped public receiver `POST /api/v1/webhooks/hubspot/{connection_id}`.
- Receiver loads the configured workspace connection and encrypted credentials, requires `status=connected`, then verifies the v3 signature and every event's `portalId` against the connection's HubSpot portal ID.
- Only Contact and Company creation/property-change subscriptions are accepted:
  - `contact.creation` → `contact.created`
  - `contact.propertyChange` → `contact.updated`
  - `company.creation` → `company.created`
  - `company.propertyChange` → `company.updated`
- Deletion subscriptions are rejected. The current planner re-reads live records; deletion routing needs tombstone semantics and an explicit destination delete policy before it is safe to enable.
- Request body is streamed with a 1 MiB cap. A batch may contain up to 100 event objects. Missing/malformed headers, expired timestamps, invalid HMAC, foreign portal IDs, duplicate event IDs in a batch, unknown subscription types, invalid object IDs, and malformed JSON are rejected.
- Event ID is transformed into a stable per-workspace/per-connection key. Identical replayed events return duplicate success; reuse with changed entity, event type, record ID, source timestamp or normalized metadata returns HTTP 409.
- The entire new batch of `IntegrationEvent` rows and outbox messages is committed in one database transaction. A failure does not acknowledge partially queued work.
- Only event metadata is persisted: object ID, subscription type, source time, entity type and normal envelope fields. Contact property values (including email), names and other webhook property values are deliberately discarded. The planner re-reads current Contact/Company data through the verified read-only adapter.
- Added optional HubSpot app client secret to the workspace credential UI, separate from the private-app access token used for API reads. The secret is encrypted in the existing credential store.
- Ordinary HubSpot access-token rotation preserves the webhook secret when the operator omits a replacement. Explicit replacement rotates it; revoking credentials removes it.
- Dashboard displays the connection-specific callback URL and accepted subscriptions.
- No database migration required.

## Setup

For an existing HubSpot app and verified workspace connection:

1. Configure the Contact and Company creation/property-change subscriptions in that HubSpot app's Webhooks settings.
2. Set the Target URL to the connection-specific SyncCore Delivery URL displayed in the HubSpot credentials panel:
   `https://<public-synccore-api-host>/api/v1/webhooks/hubspot/<connection-uuid>`
3. Enter the HubSpot app's client secret into the optional **HubSpot app client secret** field and store/rotate credentials.
4. Re-verify the HubSpot read connection.
5. Ensure the reverse proxy preserves the original HTTPS scheme, public host, path and query string when forwarding the request. The exact absolute request URI is part of the signature calculation; do not rewrite the callback path or query parameters.
6. Confirm the public HTTPS callback is reachable by HubSpot. Local synthetic tests do not establish external network reachability.

The client secret for webhook signature validation is not the same value as the private-app access token used for API reads.

## Response behavior

- Missing webhook secret: HTTP 503.
- Connection missing: HTTP 404.
- Unverified connection: HTTP 409.
- Missing/stale/invalid signature or portal mismatch: HTTP 401.
- Invalid batch, unsupported subscription or malformed payload: HTTP 400.
- Body larger than 1 MiB: HTTP 413.
- Conflicting event ID reuse: HTTP 409.
- Durable event/outbox failure: HTTP 503 so HubSpot can retry.
- Successful batch: HTTP 202 with received/new/duplicate counts and event record IDs.

## Verification

- Adapter tests cover v3 HMAC, canonical URI requirements, stale timestamps, HTTPS enforcement, Contact/Company event normalization, portal binding, unsupported/deletion topics, duplicate IDs and payload minimization.
- API tests cover batch persistence, one outbox row per new event, duplicate replay, conflicting ID reuse, invalid signatures, portal mismatch, missing secret, unverified connection and the request body cap.
- Credential-rotation test verifies that the app client secret survives rotation when omitted.
- Focused HubSpot + WooCommerce webhook suite: **17 passed** (9 HubSpot tests and 8 WooCommerce tests).
- Full backend regression: **277 passed, 1 skipped**. Python \`compileall\` passed.
- Frontend TypeScript/Vite production build passed (**1,584 modules transformed**).
- \`git diff --check\` passed; only normal Windows line-ending conversion warnings were emitted.
- API import passed; local OpenAPI exposes **75 paths**, including the HubSpot webhook receiver.
- API container rebuilt and recreated. Live API health is \`healthy\`; deployed OpenAPI contains both HubSpot and WooCommerce webhook routes; dashboard returned HTTP 200.
- Worker, PostgreSQL, RabbitMQ (healthy) and Redis remained running. No DB migration or data-volume changes.
- Synthetic requests only; no live HubSpot portal delivery or external callback reachability was verified. No provider writes and no Git commit/push.

## Explicit limits

- Only existing HubSpot app connections whose portal ID matches the selected workspace connection are accepted.
- Only v3 signatures are supported. No legacy v1/v2 fallback is provided.
- Only Contact/Company creation and property changes are accepted. Deletion events, Deals, Tickets, custom CRM objects, association events and property-value persistence are not supported.
- The new receiver has been tested with synthetic signed requests, not a live HubSpot portal. The operator must configure the app webhook target and test the external delivery.
- This phase adds source event ingestion and preview triggers only. HubSpot remains read-only; no HubSpot writes are enabled.