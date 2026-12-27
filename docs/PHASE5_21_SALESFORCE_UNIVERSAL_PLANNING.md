# Phase 5.21 — Salesforce read-only connector hardening and universal planning admission

Date: 24 December 2026

## Objective

Bring the existing workspace-isolated Salesforce Contact/Company reader into the same capability-gated universal sync preview and event-planning paths, correct stale provider admission expectations, and strengthen Salesforce instance URL validation.

## Implemented

- Added Salesforce Contact and Company to the single shared provider/entity read capability matrix.
- Updated the Universal Sync Planner and Event Sync Routes dashboard capability filters to include Salesforce, aligned with the backend capability matrix.
- Confirmed Salesforce schema discovery is already allowed through the workspace schema API and the connection read API permits cursor pagination for Contact and Company.
- Hardened `validate_salesforce_instance_url`: the configured URL must identify only the HTTPS Salesforce instance origin. User-supplied API paths are rejected so connector-owned versioned API paths cannot be prefixed or redirected by configuration.
- Added uppercase Salesforce `Id` extraction to universal sync record identity metadata. Salesforce record IDs now survive into source/target review events; they are not used as cross-provider identity matches.
- Corrected the stale provider-admission test: Salesforce is a registered, implemented read-only connector; Zoho Inventory remains blocked from workspace registration while partial.
- Added Salesforce workspace registration coverage. Registration remains pending verification, stores no credentials, and leaves `sync_enabled=false`.

## Salesforce connector boundaries

- Read-only entities: Contact and Company.
- Operations: bounded GET reads and schema discovery only.
- Workspace-owned OAuth access token; exact instance-host binding.
- Fixed SOQL field/object allowlists; Contact and Account only.
- Validated `nextRecordsUrl` cursor, HTTPS origin, public DNS check, redirects blocked, no proxy trust, bounded timeout and streamed 5 MiB response cap.
- Schema describe returns field metadata only; no sample business values are persisted.
- No Salesforce POST/PATCH/DELETE or write capability is exposed.

## Verification

- Salesforce URL validation, credentials and context binding, REST verification, fixed SOQL, pagination, limit clamping, metadata-only schema discovery, redirect/response/cursor protections, connector factory and registry tests.
- Salesforce workspace API integration test verifies connection verification, read-only data access and schema persistence without storing sample values.
- Universal planner test verifies Salesforce `Id` preservation and exact-email candidate matching against HubSpot; all candidates still require human review.
- Full backend suite after Phases 5.19–5.21: **260 passed, 1 skipped**.
- Python `compileall` passed.
- Frontend TypeScript/Vite build passed: **1,584 modules transformed**.
- `git diff --check` passed (only normal Windows LF-to-CRLF warnings were emitted).

## Deployment

- API and worker Docker images rebuilt and containers recreated.
- PostgreSQL, RabbitMQ and Redis were not recreated; existing volumes/data were preserved.
- Live API `/health`: `healthy`.
- Deployed OpenAPI exposes the universal sync-plan and universal event-route endpoints.
- Dashboard `http://127.0.0.1:5173/`: HTTP 200.
- Compose state: API and worker running; PostgreSQL, RabbitMQ and Redis running; RabbitMQ healthy.
- No database migration was required for this phase.

## Explicit limits

- Salesforce remains a read-only integration. It may participate as a source or destination for bounded preview planning, but destination writes are not enabled.
- Universal identity matches remain exact candidates requiring human review; they do not authorize synchronization.
- Native signed webhook receivers remain provider-specific. Existing source provider webhook coverage is not automatically extended to Salesforce, HubSpot, WooCommerce or ERPNext by enabling normalized event routing.
- The project still lacks generally available provider-specific destination write adapters and live end-to-end validation against separate customer tenants.
- No customer business-system records were changed. No Git commit or push was performed.