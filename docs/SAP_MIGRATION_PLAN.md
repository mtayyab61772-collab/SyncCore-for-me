[Reading 103 lines from start (total: 103 lines, 0 remaining)]

# SyncCore SAP migration plan

## Objective

Evolve the existing NEXAFAB SyncCore codebase into an SAP-focused integration platform while retaining its working Shopify connector, event pipeline, database models, audit history and dashboard foundation.

## Phase 1 — Preserve and inspect

- [x] Inspect the active backend, frontend, configuration, scripts, tests and documentation.
- [x] Identify all dependencies on the previous ERP target.
- [x] Create a source backup before editing.
- [x] Confirm the existing SAP S/4HANA Cloud sandbox connector and its read-only behavior.

## Phase 2 — Remove the previous ERP integration

- [x] Remove its environment settings and local credential entries.
- [x] Remove its connector and target-specific payload builder.
- [x] Remove target-specific API routes and transfer logic.
- [x] Remove target-specific dashboard controls and labels.
- [x] Remove obsolete write-enablement scripts and setup documentation.
- [x] Remove obsolete target-specific tests and in-repository legacy snapshots.
- [x] Preserve database models, audit history and database volumes.

## Phase 3 — Make SAP the primary ERP integration

- [x] Keep the existing SAP S/4HANA Cloud OData V2 connector.
- [x] Expose SAP status, Business Partner, Product and Sales Order reads.
- [x] Make Shopify product normalization platform-neutral.
- [x] Add a Shopify-to-SAP read-only mapping preview.
- [x] Treat exact SAP Product ID matches as candidates only; do not assume SAP Product IDs are Shopify SKUs.
- [x] Save mapping previews as auditable SAP-targeted sync runs.
- [x] Update the dashboard to show SAP as the primary ERP system.

## Phase 4 — Keep writes safe

- [x] Remove the previous ERP write path.
- [x] Keep global and SAP write gates false.
- [x] Park webhook events as awaiting SAP write enablement.
- [x] Ensure the shared SAP sandbox is only used for reads.
- [x] Return an explicit conflict response if a write execution is requested.

## Phase 5 — Launch and verify Docker

- [x] Start Docker Desktop and wait for Docker Engine readiness.
- [x] Validate the existing Compose configuration.
- [x] Build the migrated API and worker images.
- [x] Start API, worker, PostgreSQL, RabbitMQ and Redis.
- [x] Preserve existing named volumes; no volume deletion or database reset.
- [x] Verify PostgreSQL readiness, Redis PONG and RabbitMQ diagnostics.
- [x] Verify API health, Shopify connection, SAP sandbox connection and event broker.

## Phase 6 — End-to-end mapping-preview verification

- [x] Run Shopify-to-SAP read-only product mapping preview.
- [x] Save the preview to PostgreSQL and retrieve it from sync history.
- [x] Retrieve its 18 persisted audit events.
- [x] Fix async SQLAlchemy lazy-loading in the sync-run event-history endpoint by querying events explicitly.
- [x] Rebuild and restart the API container with the fix.
- [x] Re-run the complete backend test suite: 27 passed, 1 skipped.

## Verified mapping-preview result

- Shopify products reviewed: 18.
- SAP sandbox product records checked: 50.
- Exact Shopify-SKU to SAP-Product-ID matches: 0.
- Preview audit events persisted: 18 (16 informational, 2 requiring review).
- Sync run is marked preview_only. It did not write to Shopify or SAP.
- The two warning events indicate products require data review before SAP mapping.

## Current runtime

Docker Compose services are running: api, worker, postgres, rabbitmq and redis. The API is available locally at http://127.0.0.1:8001. The dashboard frontend is not served by this Compose file.

## Remaining work before production synchronization

1. Obtain a customer-authorized SAP S/4HANA tenant and confirm its communication arrangement, authentication, permissions and API capabilities.
2. Validate the customer's product identifiers, units, company/organization context and other mandatory SAP fields.
3. Implement and test SAP write operations only where the customer's API supports them. Add idempotency, retries, audit and explicit approvals.
4. Implement inventory and sales-order synchronization as separate validated workflows.
5. Build a separate SAP Business One connector if required; it is not covered by the S/4HANA connector.

## Current boundary

The shared SAP sandbox remains read-only. No SAP or Shopify business records were created, updated or deleted during this migration or mapping-preview test.


## Sandbox-safe write-readiness implementation (2026-12-06)

- The public sandbox remains read-only; the HTTP 409 from `execute=true` is intentional and must not be bypassed or converted into a false success.
- Added `GET /api/v1/sap/capabilities` so clients can distinguish a healthy read-only sandbox from a disconnected integration and can inspect the explicit write-block reason.
- SAP status now includes the stable reason code `PUBLIC_SANDBOX_READ_ONLY` and the capability description.
- The write refusal now includes `retryable: false` and a concrete next step. Retrying the same write against this sandbox cannot succeed.
- Documented future API candidates for products, business partners, sales orders and material documents. These are API candidates only; actual operations depend on the customer's SAP edition, enabled services, communication arrangement, authentication, roles and tenant configuration. Material stock remains a read API in this plan.
- No credentials, environment flags, sandbox URLs, database volumes or existing Shopify/SAP data were changed. No SAP writes were attempted.

### What can be built and tested without SAP write access

1. Canonical product, business-partner, sales-order and inventory data contracts.
2. API-specific payload builders and field mapping validators using fixtures and mocked SAP responses.
3. Idempotency keys, duplicate detection, dry-run execution, approval gates, audit events, retry classification and dead-letter handling.
4. CSRF-token and ETag handling in the customer-tenant adapter, covered by mocked protocol tests.
5. Environment separation so the public sandbox key can never be sent to a customer host and customer write credentials are never inferred from sandbox configuration.
6. End-to-end simulation against mocked SAP endpoints. Live create/update/delete verification remains pending until a customer-authorized writable tenant is available.
