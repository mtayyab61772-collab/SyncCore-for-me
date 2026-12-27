# NEXAFAB SyncCore — Development Status

Last updated: 27 December 2026

## Product direction

SyncCore is a platform-neutral business middleware product intended to connect heterogeneous business systems through schema discovery, a versioned canonical data model, deterministic semantic mapping, transformation, routing and reconciliation. SAP S/4HANA Cloud and Shopify are the first implemented/read-only provider adapters used to validate the architecture. Additional ERP, CRM, WMS, SCM, TMS and commerce systems will be added progressively.

## Implemented

- React + TypeScript dashboard for Overview, Integrations, Shopify Products, Shopify Orders, Shopify Inventory, SAP Data, Product Mapping, Sync History and Event Processing.
- FastAPI API with Shopify reads, SAP S/4HANA Cloud sandbox reads, integration status and persistent mapping-preview history.
- Shopify Admin GraphQL connector with token caching and cursor pagination.
- SAP S/4HANA Cloud OData V2 read-only connector for Business Partners, Products and Sales Orders.
- SAP status probe and bounded collection reads.
- Platform-neutral Shopify product normalization.
- Deterministic Semantic Mapping Engine foundation with canonical Product v1, a versioned semantic concept registry, provider-specific exact-path rules, explicit transformations and strict value validation.
- Workspace-scoped schema snapshots, persisted mapping rules and approval/rejection audit history (Phase 3.2).
- Read-only sample-based schema discovery and mapping preview APIs for the existing Shopify and SAP S/4HANA connectors; provider sample values are not persisted in schema snapshots.
- Authenticated semantic-mapping dashboard for schema inspection, rule approval/revocation and preview review.
- Shopify-to-SAP read-only mapping preview. Only exact matches between Shopify SKU and SAP Product ID are shown as candidates; no equivalence is assumed.
- PostgreSQL models for integration accounts, external record mappings, sync runs and sync events.
- Shopify webhook ingestion, signature verification, persistence and safe event parking.
- Docker Compose services for API, PostgreSQL, RabbitMQ and Redis, plus the event worker.
- Local secret files and dependencies excluded from Git/Docker build contexts.

## Verified before migration

- SAP S/4HANA sandbox reads passed for Business Partners, Products and Sales Orders.
- SAP sandbox mode is read-only.
- A source backup was created before applying the migration.

## Verified after migration and Docker launch

- Backend tests: 27 passed, 1 skipped.
- Frontend TypeScript/Vite production build passed before Docker launch.
- Docker Desktop and Docker Engine started successfully.
- Docker Compose built and launched API, worker, PostgreSQL, RabbitMQ and Redis.
- PostgreSQL accepted connections; Redis returned PONG; RabbitMQ diagnostics ping succeeded and its health check was healthy.
- API health endpoint returned healthy.
- Shopify status returned connected=true and configured=true.
- SAP status returned connected=true, verified=true, sandbox=true and mode=read_only.
- Event broker status returned connected.
- Former ERP API routes return HTTP 404.
- No former ERP integration names remain in the active project or local environment file.

## End-to-end mapping-preview test

- Created a Shopify-to-SAP read-only preview and persisted it to PostgreSQL.
- Retrieved the same run from sync history and successfully retrieved all 18 associated audit events.
- Shopify products reviewed: 18; SAP sandbox products checked: 50.
- Exact Shopify SKU to SAP Product ID matches: 0.
- Audit events: 16 informational and 2 warning events requiring product data review.
- Run mode/status: preview_only. No Shopify or SAP business records were written.
- Fixed an async SQLAlchemy lazy-loading issue in the run-event history endpoint by querying SyncEvent rows explicitly; rebuilt/restarted the API and verified the endpoint.

## Migration safeguards

- The previous ERP connector and its product-specific configuration, routes, payload builder, dashboard controls, setup guide and write scripts have been removed from the active application.
- Existing PostgreSQL audit records and database volumes are preserved; no database tables or volumes are dropped.
- SAP sandbox reads do not modify SAP data.
- Shopify and SAP business writes remain disabled. The event worker validates and parks Shopify product events until a customer-authorized SAP write workflow exists.
- No SAP production tenant is connected.
- SAP Business One support is not claimed; it requires a separate connector and test environment.

## Verified on 16 December 2026 — Phase 2.1 database migration foundation

- Added Alembic and an async SQLAlchemy migration environment for PostgreSQL/asyncpg.
- Added bootstrap revision `20261216_0001`; it creates missing current-schema tables/indexes and does not drop or rewrite existing tables or rows.
- Added a migration regression test that starts with a legacy-only table, applies the revision, verifies workspace tables are created, and confirms the existing integration-account row remains intact.
- Backend tests: 61 passed, 1 skipped.
- Frontend TypeScript/Vite production build passed.
- Verification used a temporary SQLite database; the configured local/customer PostgreSQL database was not migrated.

## Verified on 17 December 2026 — Phase 3.2 semantic mapping integration

- Added Alembic revision `20261217_0002` for persisted semantic concepts, workspace schema snapshots, workspace mapping rules and approval audit history. The migration is additive and non-destructive.
- Added authenticated workspace APIs for concept catalogue, provider schema discovery, schema history, mapping-rule listing/creation, owner/admin approvals, approval history and read-only mapping previews.
- Schema discovery inspects bounded Shopify and SAP connector samples and persists field paths, observed JSON types, nullable flags, sample counts and schema hashes. Sample business values are not persisted in schema snapshots.
- Curated provider rules are initialized per workspace. Only approved exact-path rules are applied; pending rules generate review warnings.
- Added mapping approval/rejection audit entries with actor, decision, note and timestamp.
- Added the Semantic Mapping Engine dashboard page with token/workspace selection, schema inspection, rule approval/revocation, canonical preview and approval history.
- Backend tests: 79 passed, 1 skipped. Frontend TypeScript/Vite production build passed.
- API integration tests use a temporary SQLite database and a deterministic mocked Shopify connector. The schema discovery connector call path is implemented, but a live SAP/Shopify discovery run was not possible in this environment.
- The local development environment currently has no DATABASE_URL, AUTH_JWT_SECRET/issuer/audience, Shopify credentials or SAP credentials configured. Consequently, the real PostgreSQL migration, authenticated UI session and live provider discovery remain unverified here.
- The existing connector clients use application-level configured credentials; they are not yet selected from workspace IntegrationConnection credential references. This limitation is surfaced in the discovery API response and must be resolved before multi-customer production use.
- No business-system writes were enabled or performed.

## Remaining production milestones

1. Obtain an authorized customer SAP S/4HANA tenant and confirm its API authentication and communication arrangement.
2. Validate SAP entity fields and customer-specific product/business-partner identifiers.
3. Implement SAP write operations only for supported APIs, with idempotency, audit, retries and explicit write gates.
4. Implement inventory and sales-order flows separately after customer field mapping and permissions are validated.
5. Build a separate SAP Business One connector if target customers require it.
6. Run end-to-end tests against authorized synthetic customer data before any production launch.


## Implemented on 19 December 2026 — Phase 4.2 workspace-aware connector integration

- Added workspace-scoped connector construction in `backend/app/services/workspace_connectors.py`. Each request builds an isolated Shopify or SAP client from the authenticated connection's resolved secret values rather than using the process-wide provider credential singleton.
- Added owner/admin-only `POST /api/v1/workspaces/{workspace_id}/connections/{connection_id}/verify`. It verifies provider identity with a read-only request, persists connection status and Shopify granted scopes, writes metadata-only audit events, and leaves synchronization disabled.
- Added bounded `GET /api/v1/workspaces/{workspace_id}/connections/{connection_id}/data/{entity_type}` for Shopify products/orders/inventory and SAP products/business-partners/sales-orders/material-stock. Provider data reads require an active workspace membership and a previously verified connection.
- Shopify workspace connections use `configuration.shop_domain` (or the external account ID) plus encrypted `client_id` and `client_secret` values. The returned Shopify store domain must match the configured workspace connection.
- SAP workspace connections use an encrypted `api_key`, but remain pinned to the existing public SAP Business Accelerator Hub sandbox. Customer-tenant URLs, customer OAuth and write access are not enabled.
- Updated the connector catalog: Shopify and SAP are now marked workspace-connection ready. Zoho remains partial and is not workspace credential integrated.
- Added application-level request-validation error redaction so malformed credential payloads cannot echo raw request inputs or validation context. Updated CORS to permit existing credential PUT/DELETE requests.
- Focused connector/credential tests: 16 passed. Full backend suite: 91 passed, 1 skipped. No live provider credentials were used; live Shopify/SAP verification remains pending.
- All supported operations in this milestone are read-only. `sync_enabled` remains false, and no business-system writes were enabled or performed.


## Implemented on 19 December 2026 — Phase 4.3 workspace connector management dashboard

- Added a dedicated Workspace connections page to the existing React + TypeScript dashboard.
- Added authorized workspace selection using the existing externally issued JWT authentication model.
- Added Shopify and SAP connection registration. Shopify store domains are constrained to bare `*.myshopify.com` hosts; SAP remains pinned to the shared public read-only sandbox.
- Added owner/admin UI controls for encrypted credential storage and rotation, credential revocation, and explicit read-only provider verification.
- Added a workspace data explorer for Shopify products/orders/inventory and SAP products/business-partners/sales-orders/material-stock. Each UI request is bounded to 25 records.
- Access tokens and provider credential inputs remain in page memory only; the UI does not save them to browser storage. Provider credential form fields clear after successful submission.
- The UI does not expose auto-sync or provider write actions. Connection `sync_enabled` remains disabled.
- Frontend TypeScript compilation and Vite production build passed. Authenticated live provider interaction was not performed because no live user JWT or new customer credentials were supplied for this milestone.


## Implemented on 19 December 2026 — Phase 5.1 workspace sync orchestration foundation

- Added workspace-scoped `WorkspaceSyncRun` and `WorkspaceSyncEvent` persistence, with additive Alembic revision `20261219_0004`.
- Added a deterministic product planner that maps source and target records through the existing semantic mapping engine and only recognizes exact canonical SKU identity. It never falls back to product names or provider-specific IDs.
- Added authenticated workspace routes to create preview-only plans and list/read workspace-scoped run history.
- Planner reads source and target through their own verified workspace connections and encrypted credential references. Both provider calls are read-only.
- Partial samples, missing or duplicate SKUs, and mapping warnings are surfaced as review conditions. A match is only a human-review candidate.
- Run/event persistence stores audit metadata and issue codes, not credentials or raw provider payloads.
- No automatic synchronization, provider writes, or changes to `sync_enabled` were introduced.
- Full backend regression suite: 96 passed, 1 skipped. Live provider plan execution was not run because no customer credentials were supplied for this milestone.


## Implemented on 19 December 2026 — Phase 5.2 canonical transformation and destination payload preview

- Added workspace-scoped destination mapping profiles, approval audit records and hashed payload-preview persistence using additive Alembic revision `20261219_0005`.
- Added a deterministic payload builder with canonical-path and destination-field allow-lists, explicit transformations, value maps, type checks, duplicate target-path checks and required-field validation.
- Added owner/admin APIs to create and approve destination rules, and workspace APIs to create/read payload previews for existing sync plans.
- Payload previews are SyncCore staging contracts, not provider API request bodies. Shopify and SAP schemas still need provider-specific write-contract verification before any executable adapter exists.
- Shopify's current Product v1 projection uses a SKU only when a record has exactly one variant; multi-variant products are sent to review, never collapsed to their first variant.
- Preview generation only creates update candidates for exact, ready canonical SKU matches. No write connector is invoked, and `sync_enabled` remains unchanged/disabled.
- Full backend suite: 102 passed, 1 skipped. No live provider write was attempted.


## Implemented on 19 December 2026 — Phase 5.3 conflict detection and idempotency foundation

- Added source/target canonical snapshot hashes, destination payload hashes and mapping-profile fingerprints to new Phase 5.2 candidate previews.
- Added workspace-scoped sync operation ledger and additive migration 20261219_0006, with a unique workspace/idempotency-key constraint, logical operation keys, content-specific idempotency keys, replay count and conflict codes.
- Added fresh read-only safety checks and workspace APIs for operations/conflicts. The checks detect changed/missing source or target records, duplicate SKU identities, incomplete samples, changed payloads and changed mapping profiles.
- Unchanged repeats are recorded as replay_detected; changed content for the same logical record pair is blocked as a conflict. Historical previews without fingerprints fail closed.
- No provider write API is called, no jobs are dispatched, and connection sync_enabled flags are not modified. A ready_for_review status is not write authorization.


## Implemented on 19 December 2026 — Phase 5.4 execution approval gate

- Added workspace execution authorization requests bound to operation identity, idempotency key, payload hash, source/target snapshots, mapping-profile hash and target connection.
- Added two-person separation of duties: any active workspace member may request approval; only a different active owner/admin may approve or reject.
- Added five-minute safety-check freshness, 15-minute request expiry, 10-minute approval expiry, fingerprint revalidation at decision time, stale request blocking and owner/admin revocation.
- Added append-only request/decision/stale/expiry/revocation audit events and workspace APIs to inspect approval records.
- Added additive Alembic revision 20261219_0007. The approval state is an internal prerequisite only; provider writes remain unauthorized and execution stays disabled.


## Implemented on 19 December 2026 — Phase 5.5 controlled execution foundation

- Added workspace-scoped execution-attempt ledger, deterministic attempt keys, replay handling, owner/admin access, and attempt history API.
- Added preflight checks for two-person approval, approval expiry, safety freshness, exact identity, connection state, preview status, and approved fingerprints.
- Internal dry-run records preflight only and performs no provider request. Live execution attempts are recorded as blocked (PROVIDER_WRITE_ADAPTER_DISABLED).
- Added migration 20261219_0008. Provider write adapters remain disabled; Shopify/SAP writes were not attempted.


## Implemented on 19 December 2026 — Phase 5.6 Shopify controlled product write adapter

- Added a Shopify Admin GraphQL productUpdate connector method using the 2026-10 identifier/product argument form.
- Added a strict product-level field allowlist (title, vendor, descriptionHtml), write_products scope verification, pre-write updatedAt comparison, and returned product identity validation.
- Added SHOPIFY_WRITE_ENABLED default-off kill switch and adapter-level tests. Variant SKU/price and inventory writes are excluded.
- Adapter is not wired into the Phase 5.5 execution endpoint; live execution remains blocked. No real Shopify API write was attempted.


## Implemented on 19 December 2026 — Phase 5.7 Shopify execution reconciliation

- Extended the guarded Shopify product adapter to perform a fresh read after a successful mutation and compare the exact approved product-level fields.
- A matching read-back is marked succeeded/verified. A failed read-back or value mismatch is returned as reconciliation_required with a safe reason code and mismatched field names.
- Added tests for successful read-back and post-write mismatch handling.
- Focused Shopify adapter and connector tests: 11 passed. Full backend suite: 125 passed, 1 skipped.
- The adapter remains separate from the Phase 5.5 execution-attempt API. Live execution remains blocked, SHOPIFY_WRITE_ENABLED defaults false, and no real Shopify write was attempted.

## Implemented on 20 December 2026 � Phase 5.8 snapshot-bound Shopify execution integration

- Captured Shopify updated_at during the existing target payload read and included it in the target snapshot hash. No additional planning read was added.
- Persisted the provider version on workspace sync operations and two-person execution authorizations. Approval request, approval decision and execution validate the exact same value.
- Added additive Alembic migration 20261220_0009 for nullable target_provider_version columns. Legacy operations without the version fail closed and must be replanned and reapproved.
- Connected the workspace execution API to the Shopify product adapter behind SHOPIFY_WRITE_ENABLED, which remains false by default. Adapter preflight validates store identity, write_products scope, product GID and approved updatedAt; post-write read-back is required for success.
- Added additive migration 20261220_0010 and per-workspace/connection/product database mutex rows, PostgreSQL SELECT FOR UPDATE serialization, operation-level idempotency across renewed approvals, safe retry generations only after proven no-write failures, and reconciliation-required handling for uncertain mutation outcomes.
- SAP writes remain blocked. Shopify variant, SKU, price and inventory writes remain unsupported. No real Shopify write was attempted.
- Focused regression suite: 30 passed. Full backend suite: 132 passed, 1 skipped. Frontend TypeScript/Vite production build passed.
- Verification used temporary test databases and fake provider connectors. Production PostgreSQL and a real customer Shopify store were not used for live execution verification.

## Implemented on 20 December 2026 — Phase 5.9 Universal Connector SDK foundation

- Added a provider-neutral connector SDK manifest with semantic version, entity, authentication, capability and multi-account-safety declarations.
- Added a trusted plugin factory registry with deterministic registration, duplicate protection, provider/context identity checks, immutable server-resolved credentials and runtime ReadConnector contract validation.
- Extended shared connector contracts with schema-discovery and webhook-ingestion capability protocols while retaining the existing read/write protocol boundaries.
- Added a provider-neutral event envelope with workspace/connection identity, provider/entity/record identity, provider and schema versions, trace metadata, timezone-aware timestamps, JSON payload validation and a deterministic workspace-scoped idempotency hash.
- Added SDK tests for manifest validation, plugin registration, factory and credential isolation, contract conformance, event serialization, idempotency and invalid payloads.
- Updated dashboard branding and overview to describe SyncCore as a vendor-neutral integration platform, show connector-readiness metrics, derive SAP status from the API, and avoid requesting Shopify/SAP data automatically when those providers are not connected.
- Added explicit disconnected-state guidance on the initial Shopify/SAP data pages and workspace connection screen. The initial Workspace connections page exposed Shopify and SAP only; Generic REST was added in Phase 5.10.
- Rewrote the README and added docs/UNIVERSAL_CONNECTOR_SDK.md to align product direction, startup ports, local testing and actual adapter support with the current code.
- Focused SDK, registry and workspace connector tests: 22 passed. Full regression and frontend builds are being re-run after these changes.
- Workspace-scoped Shopify and SAP adapters are now constructed by the trusted SDK plugin registry and perform workspace verification and bounded reads through the shared ReadConnector protocol. Legacy top-level /api/v1/shopify/* and /api/v1/sap/* routes remain provider-specific compatibility APIs.
- The workspace connection API now rejects providers that are partial/planned or lack verified workspace_connection and multi-account readiness; regression tests cover Zoho, WooCommerce, Salesforce and generic REST admission failures.
- Zoho remains partial, and WooCommerce, BigCommerce, ERPNext, Salesforce and HubSpot do not yet have complete workspace adapters. Generic REST workspace support was added in Phase 5.10 with an explicit operator hostname allowlist.
- No real provider writes or live customer integration tests were performed. Production secret manager/KMS, production PostgreSQL migration, network egress restrictions, monitoring, backup/restore and cross-provider end-to-end verification remain deployment/implementation gates.

## Implemented on 21 December 2026 — Phase 5.10 Generic REST workspace connector

- Added a read-only Generic REST adapter to the Universal Connector SDK registry, enabled only when the operator configures SYNCCORE_GENERIC_REST_ALLOWED_HOSTS with exact approved DNS hostnames.
- Added workspace endpoint configuration for a HTTPS API origin, entity-to-relative-path map and response-array key. Paths with hosts, queries, fragments, traversal segments, encoded paths or malformed entity keys are rejected.
- Added encrypted credential profiles for bearer tokens, API-key headers and HTTP Basic. Secrets are stored through the existing workspace credential endpoint, never in connection configuration or schema metadata.
- Added request hardening: HTTPS/default port only, exact host allowlist, no IP literal, DNS preflight rejects non-public addresses, redirects disabled, environment proxies disabled, bounded limit/offset pagination, 100-record page ceiling and streamed 5 MiB response ceiling.
- Added workspace Generic REST connection admission and UI configuration, connection display, authentication credential inputs, bounded data reads and a read-only schema-discovery action.
- Connected Generic REST schema discovery to the shared schema normalizer and workspace SemanticSchemaSnapshot model. Snapshots are linked to the IntegrationConnection and retain structural metadata only: field paths, observed types, schema hash/version and sample count. Sample business values and secrets are not persisted.
- Added tests for hostname allowlisting, HTTPS and endpoint validation, authentication profiles, registry admission, tenant-context isolation, redirect blocking, private DNS rejection, streamed body-size limits, limit/offset paging, schema discovery and sanitized workspace snapshot persistence.
- Focused Generic REST, schema discovery and workspace connector tests: 44 passed.
- Generic REST is read-only. It does not implement custom OAuth refresh, provider-specific cursor pagination, webhook subscriptions/signature verification, write operations or scheduled polling. APIs requiring those behaviors need a dedicated connector.
- DNS checks are an application safety layer, not an egress firewall. Production still requires network-level outbound allowlisting, managed secret storage/KMS, production database migration, logging redaction review, queue monitoring, backup/restore drills, rate-limit handling and authorized end-to-end tests.
- No real third-party API credentials were supplied and no external business-system records were written during this milestone.


## Verified on 21 December 2026 — Phase 5.11 transactional event delivery reliability

- Added `integration_event_outbox` and additive Alembic revision `20261221_0011`.
- API test events and Shopify event-webhook envelopes are committed together with their outbox delivery record. RabbitMQ outage no longer creates a gap where an event row is committed but its publication is permanently forgotten.
- The event worker now runs an outbox relay alongside the four main consumers and four dead-letter consumers. The relay uses PostgreSQL row locking with `SKIP LOCKED`, delivery leases, RabbitMQ publisher confirms and bounded exponential retry delay up to 15 minutes.
- Event status API exposes outbox pending/publishing/published totals and the dashboard adds an outbox-pending metric.
- Consumers skip messages whose persisted IntegrationEvent is already in a terminal completed/held state.
- Focused tests cover event/outbox transaction persistence, failed publication retry, confirmed publication, expired lease recovery and Alembic table creation. The focused event/migration group passed 14 tests; standalone outbox tests passed 3 tests.
- Live outbox acceptance and simulated-failure/DLQ/manual-recovery tests passed after the new API and worker images were deployed.
- Delivery remains at-least-once. A broker confirmation followed by a process crash before the database status update can cause a duplicate publication. Completed-event guards help, but a durable inbox/claim lease and destination idempotency are required before concurrent side-effecting consumers are enabled.
- Shopify product events remain parked at `awaiting_sap_write_enablement`; no SAP or Shopify business writes were performed.
- Applied the full additive Alembic chain to the active PostgreSQL database; `alembic current` reports `20261221_0011 (head)`. Existing PostgreSQL data and named volumes were retained.
- Full backend regression suite: 181 passed, 1 skipped. Focused event/migration suite: 14 passed. Frontend TypeScript/Vite production build passed.
- Rebuilt and restarted only API and worker containers. PostgreSQL, RabbitMQ and Redis containers remained running.
- Live outbox acceptance event passed from API through durable outbox, RabbitMQ publisher confirmation, worker consumption and PostgreSQL `pipeline_processed` status.
- Live synthetic failure test passed: five attempts, dead-letter transition, operator recovery through a new outbox delivery and successful processing. Outbox pending count returned to zero.
- Final caveat: delivery is at-least-once. Strong concurrent inbox claims and provider-side idempotency remain required before enabling side-effecting universal sync handlers. No customer business-system writes were performed.


## Verified on 21 December 2026 — Phase 5.12 workspace-aware universal event orchestration

- Added workspace/connection/provider/entity/source-version/schema-version/idempotency/trace metadata to integration event and outbox records. Historical global event fields remain nullable and intact.
- Added additive Alembic revision `20261221_0012`; the live PostgreSQL database was upgraded from `20261221_0011` to `20261221_0012 (head)`. The source provider column was widened to match the connector SDK's 60-character provider key contract.
- Added authenticated normalized event ingestion at `POST /api/v1/workspaces/{workspace_id}/connections/{connection_id}/events`. It enforces active workspace membership, exact connection ownership, verified connection state, entity/event naming consistency, JSON compatibility and a 1 MiB payload limit.
- Stable idempotency identities are derived from workspace, connection, provider, entity, record, source event ID and source version. Duplicate deliveries return the existing event; reused identities with changed payloads return HTTP 409.
- Added a generic `record.events` durable queue plus retry and dead-letter queues for CRM contacts/companies and other record types not represented by the product/inventory/order/fulfillment queues.
- Worker validates the generic envelope's entity type and records successful event routing. This is event ingestion/routing, not destination business-write completion.
- Added authenticated workspace-only event metadata history and owner/admin-only retry recovery. Recovery checks event ownership and requires the original connection to remain verified.
- Full backend regression suite: 187 passed, 1 skipped. Focused workspace/migration/event suite: 14 passed. Frontend TypeScript/Vite production build passed.
- API and worker images were rebuilt and only those two containers were recreated; PostgreSQL, RabbitMQ and Redis services and volumes were retained.
- Live DB-backed workspace smoke test passed: authenticated ingestion, duplicate suppression, scoped event history, `record.events` routing, RabbitMQ consumer delivery, outbox status `published`, worker status `pipeline_processed`, and workspace/connection metadata persistence were verified. Temporary workspace, event and outbox records were removed after the test.
- Current production boundary: the workspace event API is authenticated normalized ingestion, not a public webhook endpoint. Provider-specific signature verification and adapter implementations are still required. Event delivery is at-least-once; concurrent in-flight inbox claims and provider-side idempotency remain required before side-effecting universal sync handlers are enabled. No external customer business-system writes were performed.


## Implemented on 21 December 2026 — Phase 5.13 workspace event-to-sync preview routing

- Added explicit workspace Product v1 routes from a verified source connection to a verified target connection, with owner/admin controls and a preview-only mode.
- Added durable event sync triggers unique per normalized integration event and route. Worker redelivery cannot create another trigger for the same pair.
- Connected the RabbitMQ consumer to trigger creation after event-envelope validation. Event consumption does not issue provider reads or business writes.
- Added APIs to manage routes, inspect triggers for a workspace event and request a bounded read-only catalogue sync plan using the existing workspace planner.
- Added dashboard controls for route configuration, recent event metadata, trigger inspection and preview creation.
- Added additive Alembic revision `20261221_0013`, designed to tolerate tables already created by the original metadata bootstrap migration.
- Focused backend regression: 13 passed after fixing bootstrap/migration compatibility. Python compileall passed.
- Current scope is Product v1 with verified Shopify/SAP workspace connections only. The shared SAP sandbox is read-only. The event payload is a trigger signal; the existing catalogue planner re-reads bounded source/target samples and does not use the event payload as an executable destination record.
- A preview trigger is not write authorization. No automatic destination writes or customer business-record changes are enabled by this phase.
- Full regression suite, frontend production build and active-container deployment verification remain to be completed.


### Phase 5.13 final verification

- Full backend regression completed: **190 passed, 1 skipped**.
- Frontend production build succeeded using TypeScript project build and Vite (1,581 modules transformed).
- API and worker containers rebuilt/recreated; PostgreSQL migration `20261221_0013 (head)` applied successfully.
- API health and dashboard both returned HTTP 200. RabbitMQ reported connected, zero pending outbox rows and active consumers on all five main queues and their dead-letter queues.
- Live PostgreSQL trigger smoke passed: first matching delivery created one durable trigger; duplicate delivery created none; all temporary smoke records were cleaned up.
- `git diff --check` exited 0 (Git emitted only Windows line-ending conversion notices).
- No external provider write was performed and no customer business records were changed.


## Implemented on 21 December 2026 — Phase 5.14 universal canonical entity mapping

- Added a provider-neutral, versioned catalog of 18 canonical business entity families: Product, Contact, Company, Customer, Supplier, Address, Location, Warehouse, Inventory Balance, Sales Order/Line, Purchase Order/Line, Shipment, Invoice/Line, Payment and Employee.
- Added a deterministic multi-entity mapping engine with explicit source paths, data type validation, approved transformations, per-workspace rule approvals, conflict detection, privacy-safe issues and explicit-review-only identity candidates.
- Preserved Product v1's existing canonical paths; compatibility regression verifies Shopify source fields still map to `product.*`, `identifiers.*`, `inventory.*` and `pricing.*`.
- Widened the existing mapping rule model and APIs to accept canonical entity types (default remains Product for legacy clients), and validate that selected concepts belong to the selected entity.
- Added workspace APIs for canonical catalog, one-record canonical preview, entity-neutral schema discovery and schema snapshot listing. Discovery stores structural metadata only; sample business values are not persisted.
- Added the Universal Entity Mapping workbench to Workspace Connections for selecting entity/provider, discovering fields, creating rules, approving rules and previewing canonical records.
- Focused universal mapping + Product v1 regressions: **25 passed**.
- Full backend suite: **199 passed, 1 skipped**.
- Frontend build: `tsc -b && vite build` succeeded (1,582 modules transformed).
- Runtime deployment checks follow after the API image is rebuilt. This phase does not add vendor adapters or provider write capability; current provider coverage remains explicitly limited and is documented in `PHASE5_14_UNIVERSAL_CANONICAL_ENTITY_MAPPING.md`.


## Implemented and locally verified on 24 December 2026 — Phase 5.15 universal destination payload previews

- Added a deterministic universal canonical-to-destination staging mapper for all registered canonical entity types, using exact approved source paths and explicit transforms rather than AI/fuzzy matching.
- Added authenticated workspace-scoped destination mapping APIs under `/api/v1/workspaces/{workspace_id}/universal-sync`: list rules, create pending rules, owner/admin approval, and preview payloads against a supplied target schema.
- Reused the existing `DestinationMappingRule` and `DestinationMappingRuleAudit` models. No database schema change or Alembic migration was needed.
- Added target schema validation for contract identity/version, field paths, supported data types and required fields. Added canonical entity/version checks, explicit approval checks, type validation and reserved-property path rejection (including `__proto__`-style segments).
- Added a universal destination workbench in Workspace Connections for selecting canonical entity/provider, editing canonical JSON and target-schema JSON, creating/approving rules and inspecting previews.
- Added tests for contact and inventory-balance projection, pending rules, required target fields, cross-entity mapping rejection, unsafe paths, invalid email values, explicit decimal conversion, workspace isolation and existing Product v1 compatibility.
- Focused universal destination + universal mapping + existing Product v1 destination API regression: **11 passed**.
- Full backend regression suite: **208 passed, 1 skipped**. Python `compileall` completed successfully.
- Frontend TypeScript/Vite production build succeeded: **1,583 modules transformed**.
- Existing destination preview/controlled execution paths remain unchanged and Product v1-only. Event-to-sync route creation and trigger planning remain Product v1-only.
- Important boundary: the supplied destination schema is workspace-provided and marked unverified; it is not read from or validated against a live writable provider API. Previews are SyncCore staging contracts, not provider API request bodies. No provider API write or customer business-record change was performed. Preview results from this new API are not yet persisted in the existing sync-run preview ledger.
- Docker Desktop was launched and its Windows service is running, but the Docker Linux engine returned HTTP 500 from the Docker API during verification. No containers were rebuilt/restarted and no database migration was applied in this milestone. Active-container health and live deployment remain unverified.
- No Git commit or push was performed; existing working-tree modifications were preserved.


## Implemented and runtime-verified on 24 December 2026 — Phase 5.16 persistent universal destination preview history

- Added workspace-scoped persistent storage for universal destination staging previews in `universal_destination_payload_previews`.
- Added additive Alembic revision `20261224_0014` after `20261221_0013`. The migration preserves existing data and current installations; no existing tables or volumes were dropped.
- Preview creation now stores the generated staging result and metadata (provider, entity, canonical schema version, target contract/version, rule counts, creator and timestamp). The original canonical input is not persisted.
- Added SHA-256 target-schema and preview-context fingerprints. Hashes identify the target schema and the exact generated staging result.
- Added workspace-scoped paginated history and preview-detail endpoints. All list/detail reads require active workspace membership; cross-workspace preview access returns not found.
- Added persistent history and saved-preview inspection to the Universal Destination Workbench.
- Added regression tests covering creation, stored output, hash shape, non-executable status, workspace isolation, filtering and pagination.
- Focused universal destination test group: **9 passed**. Full backend suite: **208 passed, 1 skipped**. Python compileall passed.
- Frontend TypeScript/Vite build passed (1,583 modules transformed).
- Docker API and worker images rebuilt; only API and worker containers were recreated. PostgreSQL, RabbitMQ and Redis containers/volumes were retained.
- Applied migration to the active PostgreSQL database; `alembic current` reports `20261224_0014 (head)`.
- Live API `/health` returned healthy; OpenAPI exposes preview create/list/detail endpoints. API, worker, PostgreSQL, RabbitMQ and Redis were running; RabbitMQ health check passed.
- Started Vite locally at `http://127.0.0.1:5173/`. The automatic ngrok predev hook was bypassed; no public tunnel was intentionally opened or verified.
- Remaining boundary: previews are still staging contracts against workspace-supplied, unverified schemas. No provider API write is authorized. Existing event-to-sync routing remains Product v1-only; broader provider adapters, provider schema discovery and full provider/entity end-to-end tests remain unfinished.
- No customer business-system write was performed. No Git commit or push was performed; pre-existing working-tree changes remain untouched.

## Implemented and verified on 24 December 2026 — Phase 5.17 WooCommerce read-only workspace connector

- Added a workspace-isolated WooCommerce REST API v3 read connector, registered through the existing connector SDK. WooCommerce is no longer marked planned; its registry capability is read_only and multi_account_ready.
- Added strict HTTPS store validation and hostname matching, per-workspace encrypted consumer key/secret resolution, HTTPS Basic Auth, fail-closed public DNS checks, redirect blocking, no proxy-environment trust, bounded timeout, and streamed 5 MiB response cap.
- Exposes bounded GET-only reads for products and orders with page/per_page cursors and WooCommerce pagination response headers. No write methods or automatic sync are enabled.
- Added sanitized schema discovery for up to ten source records; the shared schema inference stores field paths/types and hashes, not sample business values. Workspace schema API and dashboard now permit WooCommerce discovery.
- Added connection registration and credential inputs in the dashboard for WooCommerce.
- Full backend tests: **219 passed, 1 skipped**. Focused WooCommerce adapter/lifecycle group: **11 passed**. Python compileall passed. Frontend TypeScript/Vite build passed (1,583 modules transformed).
- Mocked test transports and an in-memory database were used; no real merchant store or customer data was accessed.
- Remaining limits: no WooCommerce write, webhook or automatic event-driven sync; products and orders only; all destination previews are still non-executable staging; event-to-sync planner remains Product v1-only. BigCommerce, ERPNext, Salesforce, HubSpot and complete Zoho/WMS/SCM/TMS adapters are not complete.
- No customer business-system records were changed. No Git commit or push was performed.

## Implemented on 24 December 2026 — Phase 5.18 ERPNext/Frappe read-only connector

- Added a workspace-isolated Frappe/ERPNext REST adapter and moved ERPNext from planned to read_only / multi_account_ready in the connector catalog.
- Supports 15 normalized entity keys mapped to an explicit DocType allowlist: Item, Contact, Company, Customer, Supplier, Address, Warehouse, Bin, Sales Order, Purchase Order, Delivery Note, Sales Invoice, Payment Entry, and Employee.
- Uses per-workspace encrypted API key/secret credentials with the documented Frappe token authorization header. Verification invokes one fixed identity GET; entity reads use only GET resource collection routes. No arbitrary DocTypes or RPC paths can be selected.
- Pagination uses Frappe limit_start and limit_page_length; per-page limit is capped at 100. HTTPS-only URL validation, account-host matching, DNS checks, redirect blocking, proxy bypass, timeout and 5 MiB response limits are enforced.
- Added schema discovery through bounded samples (maximum ten records); only schema fields/types and fingerprints are persisted, not record values.
- Added ERPNext registration, credentials, entities and schema discovery to the workspace dashboard. Added API-level tests for registration, verification, read and sanitized schema snapshot.
- Focused ERPNext tests: **18 passed**. Full-suite and frontend-build results will be recorded after final verification. Mocked provider responses and in-memory DB are used; no real ERPNext tenant has been accessed.
- Explicit limit: read-only only; no provider write, webhook, automatic sync, or universal event routing. Site-specific roles, custom DocTypes and fields still need qualification.
- Other unfinished providers remain BigCommerce, Salesforce, HubSpot, full Zoho, WMS, SCM and TMS integrations. Universal destination previews remain non-executable staging.
- No customer business-system write, Git commit, or Git push was performed.

### Phase 5.18 final verification and runtime deployment — 24 December 2026

- Full backend regression: **229 passed, 1 skipped**; Python compileall passed.
- Frontend TypeScript/Vite production build succeeded (1,583 modules; JS bundle 338.17 kB).
- Rebuilt and restarted the API and worker containers with ERPNext support. API `/health` returned `healthy`; dashboard on `127.0.0.1:5173` returned HTTP 200.
- `docker compose ps`: API, worker, PostgreSQL, RabbitMQ and Redis all running; RabbitMQ healthy.
- PostgreSQL remained at Alembic head `20261224_0014`; no new migration was necessary for this connector phase.
- `git diff --check` passed; only standard Windows line-ending conversion notices were emitted.
- No real ERPNext/WooCommerce tenant credentials were used, no customer provider records were changed, and no Git commit/push was made.


## Implemented on 24 December 2026 — Phase 5.19 HubSpot read-only CRM connector

- Added workspace-isolated HubSpot CRM Objects API adapter using the current dated `2026-09` endpoints, a workspace-owned private-app/service-key token and Bearer authentication.
- Connector catalog and workspace registration now support HubSpot as read_only / multi_account_ready. The UI supports numeric portal ID registration, encrypted token storage, and contact/company data reads.
- Explicit entity/property allowlists are contacts and companies only. Verification performs one bounded read request to each object type; reads use GET only, max 100 records/page, and `paging.next.after` pagination.
- Schema discovery samples at most 10 records and persists field shape only. Deals are excluded until SyncCore has a canonical CRM deal entity.
- Security includes a fixed HubSpot API origin, DNS public-address validation, no redirects/proxy trust, bounded timeout and 5 MiB streamed response cap, workspace context checks and cursor validation.
- Focused HubSpot tests: **14 passed**. Full backend suite: **245 passed, 1 skipped**. Python compileall passed. Frontend TypeScript/Vite production build passed (1,584 modules; JS 349.84 kB).
- Tests used mocked API responses and in-memory SQLite. No real HubSpot tenant was accessed.
- Limits: no writes, webhooks, automatic event sync, deals, tickets or custom objects. The entered portal ID is a user-supplied connection label and is not cross-checked against token identity. Product v1 remains the only event-to-sync route type; universal destination previews remain staging-only.
- No customer business-system writes, Git commit, or Git push were performed.

### Phase 5.19 live deployment verification — 24 December 2026

- API and worker Docker images rebuilt; API and worker containers recreated successfully. PostgreSQL and RabbitMQ containers remained running; Redis remained running.
- Live API health: `{"status":"healthy","service":"nexafab-synccore-api"}`.
- Dashboard `http://127.0.0.1:5173/`: HTTP 200.
- PostgreSQL current Alembic revision: `20261224_0014 (head)`; no migration was needed for Phase 5.19.
- Live OpenAPI contains the workspace schema discovery route.
- API, worker, PostgreSQL, RabbitMQ and Redis all running; RabbitMQ health check passed.
- `git diff --check` passed (only standard Windows LF-to-CRLF warnings).
- No real HubSpot tenant was connected and no customer records were modified.


## Implemented on 24 December 2026 — Phase 5.20 Salesforce read-only CRM connector

- Added a workspace-isolated Salesforce REST v66.0 adapter and moved Salesforce from planned to read_only / multi_account_ready in the provider catalogs.
- Supports canonical contact → Salesforce Contact and company → Salesforce Account; uses static field lists and SOQL generated internally only.
- Workspace admin enters a validated *.salesforce.com instance URL and a pre-issued OAuth access token; the token is stored through the existing encrypted credential mechanism and sent only as Bearer auth.
- Reads use GET-only REST queries, max 100 records per first page, and validate same-version nextRecordsUrl cursors. Schema discovery uses allowlisted sObject describe metadata; no customer record values are sampled or saved.
- Dashboard now supports Salesforce connection registration, access-token entry, contact/company data reads and schema discovery.
- Focused Salesforce tests: 15 passed. Full backend suite: 260 passed, 1 skipped. Python compileall passed. Frontend TypeScript/Vite production build passed (1,584 modules; JS 353.08 kB).
- Tests use mocked responses and in-memory SQLite; no real Salesforce org was accessed.
- Boundaries: no token issuance/refresh; user must supply/rotate a pre-issued token. Read-only for Contact and Account only; no Leads, Opportunities, Cases, custom objects, writes, webhooks, CDC, Platform Events or automatic sync. The product event router remains Product v1-only, and universal destinations remain preview-only.
- No real customer records were read/modified, no provider writes, and no Git commit or push were performed.

## Implemented and runtime-verified on 24 December 2026 — Phase 5.19 universal multi-entity sync planning

- Added a shared provider/entity read capability policy and a deterministic universal sync planner for entities in the canonical catalog.
- Enabled bounded read-only planning only when both verified source and target providers expose the selected canonical entity. Current matrix: Shopify (Product/Sales Order), WooCommerce (Product/Sales Order), ERPNext (15 canonical entity types), HubSpot (Contact/Company), Salesforce (Contact/Company; see Phase 5.21), and SAP S/4HANA sandbox (Product/Sales Order/Inventory Balance).
- Existing Shopify ↔ SAP Product v1 planning retains its legacy SKU-focused behavior. Other combinations use explicit approved canonical mapping rules and exact declared identity candidate fields.
- Duplicate identity candidates are blocked; incomplete samples are flagged; names and provider-local IDs are not used as cross-provider identity. Every universal identity match is review-only.
- Added Universal Sync Planner UI with live connection capability intersection, entity selection, bounded page size, preview output and workspace run history.
- Full backend regression after Phases 5.19–5.21: **260 passed, 1 skipped**; Python compileall passed.
- Frontend TypeScript/Vite build passed (1,584 modules transformed).
- The API and dashboard were deployed and verified; detailed behavior is documented in PHASE5_19_UNIVERSAL_MULTI_ENTITY_SYNC_PLANNING.md.

## Implemented and runtime-verified on 24 December 2026 — Phase 5.20 universal event-to-preview routing

- Moved the provider/entity capability matrix to app.services.provider_entity_capabilities and reused it for manual planning, event-route creation, worker-side trigger generation and dashboard filtering.
- Event routes accept registered canonical entities only when both verified connection providers expose bounded read paths for that entity.
- Worker routing now creates durable idempotent preview triggers for all configured supported provider/entity combinations; the trigger plan uses the route's actual canonical entity rather than hardcoding Product.
- Added HubSpot Contact → ERPNext Contact trigger and plan regression, duplicate-delivery/idempotency checks, provider/entity mismatch rejection, and verification that sync remains disabled and no provider writes occur.
- Focused event + universal planner regressions: **17 passed** before Salesforce additions. Full backend suite after all combined changes: **260 passed, 1 skipped**.
- Updated Event Sync Routes dashboard to select canonical entity based on the common capabilities of the two connections.
- API and worker images rebuilt and containers recreated. PostgreSQL, RabbitMQ and Redis remained running; RabbitMQ healthy. Live API /health returned healthy. Deployed OpenAPI contains the sync-plan and event-route endpoints. Dashboard http://127.0.0.1:5173 returned HTTP 200.
- Normalized event routing is supported; native signed webhook ingestion is still provider-specific. This phase does not imply live webhook coverage for every provider. Details: PHASE5_20_UNIVERSAL_EVENT_TO_PREVIEW_ROUTING.md.

## Implemented and runtime-verified on 24 December 2026 — Phase 5.21 Salesforce universal planning hardening

- Added Salesforce Contact/Company to the shared provider/entity matrix and both relevant dashboard capability filters.
- Hardened Salesforce instance URL validation to reject API-path suffixes; provider-owned API paths are constructed only by the connector.
- Preserved Salesforce uppercase Id in universal plan record references without treating provider record IDs as shared identity.
- Corrected stale Salesforce admission expectation and added positive registration coverage. Salesforce registration starts pending, remains read-only, and sync_enabled=false; partial Zoho registration remains blocked.
- Salesforce connector + API integration regressions cover URL/token/context checks, fixed GET/SOQL, pagination, metadata-only schema discovery, response/redirect/cursor safeguards, connector factory/registry, and end-to-end workspace verify/read/schema APIs.
- Added Salesforce → HubSpot Contact universal plan test; exact email candidate is always human-review-only.
- Full backend regression: **260 passed, 1 skipped**. Python compileall passed.
- Frontend build: TypeScript/Vite passed with **1,584 modules transformed**.
- git diff --check passed; Windows line-ending notices only.
- API and worker images rebuilt and containers recreated. Live API health is healthy; deployed sync-plan and event-route endpoints are present; dashboard HTTP 200. PostgreSQL, RabbitMQ, Redis remain running, RabbitMQ healthy. No database migration was required.
- Details: PHASE5_21_SALESFORCE_UNIVERSAL_PLANNING.md.

## Current production-readiness boundary — 24 December 2026

- The newly generalized planner and event route pipeline are read-only previews. There is no universal production destination-write engine for all configured providers.
- Salesforce, HubSpot, WooCommerce, ERPNext and SAP S/4HANA connectors remain read-only. Shopify has the existing separate guarded Product v1 execution path; that does not equal universal entity write support.
- Native signed webhooks and tenant-specific retries/verification are not implemented for every provider. Worker routing handles normalized workspace events and preview triggers only.
- Destination payload previews can be persisted, but schemas supplied by a workspace may be unverified; a staging preview is not necessarily a provider-valid writable request body.
- No live customer tenant end-to-end write qualification has been completed for the universal platform. WMS, SCM and TMS connector families are not implemented as full providers.
- No production/customer records were written during these phases. No Git commit or push was made; existing uncommitted user changes were preserved.


### Phase 5.20 live deployment verification — 24 December 2026

- API and worker Docker images rebuilt; only the API and worker containers were recreated.
- API health returned healthy; dashboard returned HTTP 200.
- Database migration head remained 20261224_0014 (head); no migration was needed.
- Live OpenAPI exposed workspace entity-read and schema-discovery endpoints.
- All five services (API, worker, PostgreSQL, RabbitMQ and Redis) were running; RabbitMQ reported healthy.
- git diff --check passed (standard Windows line-ending notices only).
- No real Salesforce tenant was connected and no customer records were changed.


## Implemented and runtime-verified on 24 December 2026 — Phase 5.22 signed WooCommerce webhook ingress

- Added a WooCommerce webhook adapter implementing the existing webhook-ingestion contract.
- Added public, connection-scoped receiver POST /api/v1/webhooks/woocommerce/{connection_id}. The selected connected workspace connection supplies the encrypted webhook secret; raw-body Base64 HMAC-SHA256 verification and exact HTTPS store-source binding are required.
- Enforces 1 MiB request size while streaming. Accepts Product created/updated and Order created/updated. WooCommerce Order topics normalize to canonical sales_order.
- Uses a stable per-connection Delivery ID hash as event key. Exact retries are idempotent; conflicting reuse of a delivery ID returns HTTP 409. The IntegrationEvent and outbox intent are persisted in one DB transaction.
- Event payload stores only provider record ID, topic, source version and envelope metadata. Raw WooCommerce order/product body, billing email and line items are not copied into the event/outbox; the universal planner re-reads via the read-only provider connector.
- Workspace credential UI accepts optional webhook secret; backend preserves it through ordinary Woo API key rotation when omitted. Explicit new value rotates it. Revoking connection credentials removes it.
- Dashboard shows per-connection webhook Delivery URL and supported topics. WooCommerce admin must be configured manually; SyncCore does not create the remote webhook.
- WooCommerce webhook + credential rotation regression: **8 passed**. Full backend regression after Phase 5.22: **268 passed, 1 skipped**. Python compileall passed.
- Frontend TypeScript/Vite production build passed: **1,584 modules transformed**.
- git diff --check passed with normal Windows line-ending notices only. API import passed; local OpenAPI has **74 paths**, including the new receiver.
- Rebuilt and recreated only API container. Live /health returned healthy; deployed OpenAPI includes the WooCommerce webhook endpoint; dashboard returned HTTP 200. Worker, PostgreSQL, RabbitMQ (healthy), and Redis remained running. No DB migration or volume changes.
- No WooCommerce merchant/store was connected to the public callback during these tests; callback authenticity and event persistence were tested with signed synthetic requests. No provider writes and no Git commit/push.
- Detailed setup and security boundaries: PHASE5_22_WOOCOMMERCE_SIGNED_WEBHOOK_INGRESS.md.

## Current production-readiness boundary after Phase 5.22

- WooCommerce native ingestion accepts Product and Order create/update topics only. The route must be publicly reachable over HTTPS and each store administrator must configure the callback and secret.
- Native signed webhooks remain not implemented for HubSpot, ERPNext and Salesforce. Shopify retains its existing native receiver. The normalized event/worker pipeline is provider-neutral but does not itself create provider-specific webhooks.
- Universal destination writes remain unavailable for non-Shopify providers. The multi-entity planner and current generalized event routing create review-only plans/triggers.
- Shopify's existing guarded Product v1 write path remains provider/entity-specific; it is not a universal destination writer.
- Live customer tenant qualification and end-to-end provider-to-provider write testing remain outstanding. BigCommerce and complete WMS/SCM/TMS adapters remain unimplemented.


## Implemented on 24 December 2026 — Phase 5.24 universal snapshot-bound safety ledger

- Added POST /api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/universal-safety-checks for the new multi-entity planner.
- The endpoint checks workspace/run/connection scope and the centralized provider/entity read capability map, re-reads bounded source and target samples, applies the latest deterministic mapping rules, builds destination staging previews, and persists a batch preview plus operation candidates in the existing run/preview/operation tables.
- Added SHA-256 source and target canonical snapshot hashes, provider version capture where available, destination payload hash, target schema hash, and combined source/target/destination mapping profile hash.
- Unchanged rechecks reuse the existing logical operation row and increment seen_count. Changed mapping/payload/snapshot content changes the idempotency fingerprint.
- Universal operations remain status=conflict with explicit human-review, target-schema-unverified and execution-disabled conflict codes. The existing execution API returns HTTP 409 for these operations and does not create an execution-attempt row.
- Universal Sync Planner dashboard now has an editable target-schema JSON input and a Run universal safety checks action with conflict/fingerprint results.
- No database schema changes or migration were required.
- Full backend regression: **279 passed, 1 skipped**. The final changed safety integration tests passed **2/2** after adding the execution API fail-closed assertion.
- Python compileall passed. Frontend TypeScript/Vite build passed (1,584 modules transformed).
- git diff --check passed (only normal Windows LF-to-CRLF warnings). API import passed; local OpenAPI has **76 paths**, including the universal safety endpoint.
- No provider writes, no Git commit/push, no database migration, and no external customer tenant was used in the new API test.
- Detailed behavior and limits: PHASE5_24_UNIVERSAL_SNAPSHOT_SAFETY_LEDGER.md.

## Current production-readiness boundary after Phase 5.24

- Universal multi-entity planning and safety fingerprinting are now integrated, but universal operations are intentionally blocked and cannot be authorized through the existing execution API.
- Target schemas are operator-supplied staging contracts and have not been verified against provider write APIs.
- There is still no provider-neutral destination write adapter. Shopify's separate guarded Product v1 path is not expanded by this phase.
- Next safe milestone is live-provider schema verification plus provider-specific write adapter contracts and sandbox contract tests; only after those pass should any provider/entity execution gate be considered.
- API code has been locally verified; container rollout for Phase 5.24 is recorded separately after Docker health/deployment checks.


## Phase 5.24 deployment verification — 24 December 2026

- Built the updated API image and recreated only `nexafab-synccore-main-api-1`.
- Live API `/health` returned `healthy`.
- Live deployed OpenAPI contains **76 paths** and confirms `POST /api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/universal-safety-checks`.
- Dashboard `http://127.0.0.1:5173/` returned HTTP 200.
- Worker, PostgreSQL, Redis and RabbitMQ were not recreated; all remain running and RabbitMQ is healthy.
- No database migration, volume reset or data change was performed.



## Implemented and runtime-verified on 24 December 2026 — Phase 5.25 provider-neutral destination write contracts

- Added immutable provider-neutral destination write request, provider receipt, fresh read-back and reconciliation contracts. Write requests bind workspace/connection/provider/entity/record identity, idempotency key, exact payload hash, expected provider version, target-schema hash and mapping-profile hash.
- Payload fingerprint validation rejects non-JSON and non-finite values. Provider receipts must match the original provider/entity/record/idempotency identity. Reconciliation only reports verified after an accepted receipt, matching record identity, matching resulting/read-back provider version when available, and exact read-back equality for every requested nested payload field.
- Added a runtime-checkable DestinationWriteConnector contract. Connector SDK write manifests now require read + idempotent_write + source_version + optimistic_concurrency; runtime registration rejects adapters which do not implement both write and read-back methods.
- No provider execution endpoint, write dispatch, database migration, schema alteration, or kill-switch change was introduced. The Phase 5.24 universal execution fail-closed policy and separate Shopify Product execution protections remain unchanged.
- Fixed a cross-provider safety-ledger defect: provider versions supplied by adapters now participate in target snapshot hashing for every provider, not only Shopify. The existing hash structure for Shopify and unversioned providers is preserved. This makes WooCommerce version changes produce a new content-specific operation fingerprint as intended.
- Focused destination-write contract + connector SDK tests: 18 passed. Focused regression for WooCommerce target-version fingerprinting, safety hashing, destination-write contracts and SDK admission: 24 passed.
- Full backend regression after all changes: **293 passed, 1 skipped**. Python compileall passed.
- Frontend TypeScript/Vite production build passed: **1,584 modules transformed**.
- `git diff --check` passed after implementation.
- Rebuilt and recreated only API and worker Docker containers using the external local environment file. Live API `/health` returned `healthy`; dashboard `http://127.0.0.1:5173/` returned HTTP 200. API and worker are running; PostgreSQL, RabbitMQ (healthy) and Redis remained running and were not recreated.
- No new migration or database-volume changes. No live customer tenant, provider business-record writes, Git commit or push.

## Current production-readiness boundary after Phase 5.25

- Phase 5.25 is a shared contract and connector-admission foundation, not a universal write engine. No non-Shopify destination write adapter is activated.
- The universal Phase 5.24 execution path remains blocked until provider-specific target schemas, idempotency behavior, optimistic concurrency semantics and sandbox read-back contracts are independently verified.
- Next safe milestone: adapt the existing guarded Shopify Product adapter to the shared contract without relaxing its default-off setting or existing execution gate, then qualify other provider/entity adapters individually against authoritative provider documentation and test tenants.


## Implemented on 24 December 2026 — Phase 5.26 Shopify destination-write contract adapter

- Added `apply_destination_write` and `read_back_destination_record` to the workspace-scoped Shopify adapter, implementing the Phase 5.25 shared contract while retaining read/verify methods.
- Enforces workspace/connection/provider/entity binding, strict Shopify Product GID, product-field allowlist, `SHOPIFY_WRITE_ENABLED` default-off, authenticated store identity, `write_products` scope and exact `updatedAt` precondition.
- Ambiguous mutation outcomes or unconfirmed provider identity/version return an `unknown` receipt; no automatic retry is performed. Fresh product read-back is converted to the shared `ProviderReadback` model for central reconciliation.
- Added successful shared-contract reconciliation, cross-workspace rejection and stale-version no-write tests. Focused related regression: 33 passed. Python compileall passed.
- No execution route, SDK write manifest registration, universal write dispatch, database migration, kill-switch activation, live provider call, customer-record write, Git commit or push.
- Full regression/build/deployment verification will be recorded after the checkpoint tests complete. Details: `PHASE5_26_SHOPIFY_DESTINATION_WRITE_ADAPTER.md`.

### Phase 5.26 final verification — 24 December 2026

- Full backend regression: **295 passed, 1 skipped**. The final focused adapter/contract/workspace regression, including runtime protocol admission, passed **33/33**.
- Python compileall passed. Frontend TypeScript/Vite production build passed (**1,584 modules transformed**).
- `git diff --check` passed; Git emitted only existing Windows LF-to-CRLF working-copy notices.
- API and worker Docker images rebuilt and both containers recreated. PostgreSQL, RabbitMQ and Redis were left running; RabbitMQ remained healthy.
- Post-deployment API `/health` returned `healthy`; deployed OpenAPI retained the universal safety-check route; dashboard returned HTTP 200. All five Compose services were running.
- No migration or volume reset. `SHOPIFY_WRITE_ENABLED` remains default-off. No live Shopify/customer connection, provider write, Git commit or push.


## Implemented on 24 December 2026 — Phase 5.27 controlled execution shared-write integration

- Replaced the legacy Shopify-specific execution dispatch with the runtime `DestinationWriteConnector` contract. Execution validates workspace/connection/provider binding, canonical payload hash equality with the approved operation, and passes the exact payload, idempotency key, expected provider version, mapping profile hash and versioned Shopify product schema fingerprint in `DestinationWriteRequest`.
- The durable attempt reservation and existing target lock still precede provider mutation. A provider `accepted` receipt is not success by itself: fresh read-back and `reconcile_destination_write` are mandatory. Unknown/rejected receipts, missing read-back and identity/version/value mismatches remain non-success; duplicate attempts replay without a second dispatch.
- Existing two-person approval, separation-of-duties, expiry, freshness, fingerprint, idempotency and default-off Shopify kill-switch checks remain in place.
- Focused execution/adapter/contract/lock tests: **27 passed**. Full backend regression: **295 passed, 1 skipped**. Python compileall passed. Frontend production build passed (1,584 modules). `git diff --check` passed (only existing Windows line-ending notices).
- Important limitation: the versioned target-schema fingerprint is persisted with the execution attempt and write request, but not yet as an independent field on the operation/authorization database records. Phase 5.28 must add that schema-to-approval binding through a migration and approval API updates; legacy approvals must fail closed until revalidated.
- No live Shopify mutation, no migration, no volume reset, no Git commit or push. Details: `PHASE5_27_CONTROLLED_EXECUTION_SHARED_WRITE_CONTRACT.md`.

### Phase 5.27 deployment verification — 24 December 2026

- Rebuilt and recreated API + worker Docker images/containers successfully; PostgreSQL, RabbitMQ and Redis remained running. API and worker both returned to running state; RabbitMQ reported healthy.
- Fresh API `/health` returned `healthy`; the deployed OpenAPI document contains the controlled execution-attempt route; dashboard returned HTTP 200.
- Runtime inspection confirmed `SHOPIFY_WRITE_ENABLED=false`. No real Shopify write was enabled or sent.


## Implemented on 24 December 2026 — Phase 5.28 target-schema-bound approval

- Added nullable `target_schema_hash` to the two-person authorization model and Alembic revision `20261224_0015`. Existing approval history is preserved; legacy null values are intentionally non-executable.
- Approval request validation now requires a lowercase SHA-256 schema fingerprint in operation metadata and an exact match with the stored safety preview. The fingerprint is copied into authorization records and request/decision audit metadata.
- Approval revalidation marks approvals stale when the operation/preview schema changes. Controlled execution independently compares authorization, operation and preview schema fingerprints, then passes the approved preview schema hash into `DestinationWriteRequest`. Shopify's own versioned field allowlist is stored separately as `adapter_contract_hash`.
- Added regression for schema-change invalidation and legacy missing-fingerprint rejection. Focused schema/approval/migration/adapter tests: **34 passed**.
- Universal safety's existing review-only conflicts and the Shopify default-off kill switch remain unchanged. No live provider writes, Git commit or push. Details: `PHASE5_28_TARGET_SCHEMA_BOUND_APPROVAL.md`.

### Phase 5.28 final verification and deployment — 24 December 2026

- Full backend regression: **297 passed, 1 skipped**. Focused schema/approval/migration/adapter suite: **34 passed**. Frontend TypeScript/Vite production build passed (1,584 modules). `git diff --check` passed; only existing Windows LF-to-CRLF working-copy notices were emitted.
- Production database was confirmed at Alembic revision `20261224_0014`, then migrated transactionally to `20261224_0015 (head)`. The migration added nullable `target_schema_hash` to the authorization table; no existing rows or data were deleted.
- API and worker Docker images rebuilt and containers recreated successfully. PostgreSQL, RabbitMQ and Redis remained running; RabbitMQ healthy. API `/health` returned `healthy`; deployed OpenAPI includes both approval and execution routes; dashboard returned HTTP 200.
- Runtime inspection reconfirmed `SHOPIFY_WRITE_ENABLED=false`. No real Shopify writes were enabled or performed.


## Implemented on 24 December 2026 — Phase 5.29 provider/entity write admission

- Added explicit immutable write-capability policy states for adapter availability, provider schema verification, tenant qualification and operator enablement. Read capability is separate and does not imply write capability.
- Shopify Product adapter is present but remains unqualified (schema_verified=false, tenant_qualified=false, execution_enabled=false). All other provider/entity pairs remain without an admitted writer.
- Controlled execution blocks unqualified provider/entity writes before credential resolution or connector construction, even if the environment kill switch is manually enabled.
- Added deterministic capability-policy SHA-256 fingerprint, persisted it in two-person approvals via migration 20261224_0016, added request/decision audit data, invalidated approvals after policy changes, and bound it into execution attempt keys/results. Legacy null capability approvals fail closed.
- Focused approval/capability/migration tests: **22 passed**. Full backend regression and production migration are pending.
- No live provider writes, Git commit or push. Details: PHASE5_29_PROVIDER_WRITE_CAPABILITY_ADMISSION.md.

### Phase 5.29 final verification and deployment — 24 December 2026

- Full backend regression: **303 passed, 1 skipped**. Focused approval/capability/migration tests: **22 passed**. Python compileall passed; `git diff --check` passed (Git only reported existing Windows LF-to-CRLF notices).
- API and worker Docker images rebuilt and containers recreated. Production database migrated from `20261224_0015` to `20261224_0016 (head)`; the new nullable capability fingerprint column was added without deleting approval history.
- Fresh API health returned `healthy`; approval and execution routes are present in deployed OpenAPI; dashboard returned HTTP 200. PostgreSQL, RabbitMQ (healthy), Redis, API and worker are running.
- Runtime check: `SHOPIFY_WRITE_ENABLED=false`, Shopify Product `admitted=false`, block reason `PROVIDER_SCHEMA_NOT_VERIFIED`, policy hash length 64. No provider credentials were resolved for unqualified execution; no real Shopify write occurred.


## Implemented on 24 December 2026 — Phase 5.30 Shopify read-only provider qualification

- Added `backend/app/services/shopify_qualification.py` with a read-only Shopify Admin GraphQL qualification query and deterministic schema-evidence hash.
- The qualification evaluator checks authenticated shop-domain binding, `read_products` + `write_products` scopes, `ProductUpdateInput` allowlisted fields, `ProductUpdateIdentifiers.id`, Product read-back fields, and the `productUpdate(identifier, product)` mutation argument contract.
- A successful technical schema check deliberately does not enable writes: tenant qualification remains false until an operator confirms the store is an approved development tenant. No capability policy was promoted.
- Runtime preflight on the running API container found Shopify credentials/domain unavailable to the process (`shopify_is_configured=false`), API version default `2026-10`, and `SHOPIFY_WRITE_ENABLED=false`. Live identity/scope/schema introspection therefore could not be run.
- Focused qualification/capability/adapter tests: **18 passed**. Full backend regression: **308 passed, 1 skipped**. Python compileall passed; `git diff --check` passed (only existing LF-to-CRLF notices).
- No live Shopify mutation, no provider data change, no migration, no Git commit or push. Details: `PHASE5_30_SHOPIFY_READ_ONLY_QUALIFICATION.md`.


### Phase 5.30 final verification and deployment — 24 December 2026

- Full backend regression re-run: **308 passed, 1 skipped** in 141.93 seconds. Python compileall passed.
- Frontend TypeScript/Vite production build passed: **1,584 modules transformed**. `git diff --check` passed; Git emitted only Windows LF-to-CRLF working-copy notices.
- API and worker Docker images rebuilt with the Phase 5.30 qualification module and containers recreated using the required local environment file. PostgreSQL, RabbitMQ and Redis were not recreated; all five services are running and RabbitMQ is healthy.
- API `/health` returned `healthy`; deployed OpenAPI includes safety-check, authorization, execution-attempt and universal safety routes. Database remains at `20261224_0016 (head)`; no migration was required.
- Dashboard identity verified as NEXAFAB SyncCore on `http://127.0.0.1:5173/` (HTTP 200). Port 5174 is not currently serving; no listener was started or disturbed.
- Runtime safety gates verified inside the rebuilt API: Shopify credentials not configured, `SHOPIFY_WRITE_ENABLED=false`, Shopify Product `admitted=false`, block reason `PROVIDER_SCHEMA_NOT_VERIFIED`, and Phase 5.30 qualification module imports successfully.
- No live provider mutation, no secret disclosure, no database-volume reset, no Git commit or push.


## Implemented and deployed on 24 December 2026 — Phase 5.31 atomic concurrency admission gate

- Identified a provider-level correctness gap: Shopify Product's current GraphQL `productUpdate` mutation does not expose an atomic expected-version/compare-and-set argument. SyncCore's internal target lock cannot prevent Shopify Admin or another app from changing the product between SyncCore's pre-read and mutation.
- Added `concurrency_guard_verified` as an independent mandatory write-admission gate. Capability policy fingerprints now include this gate, invalidating prior approvals after policy changes. Added `PROVIDER_ATOMIC_CONCURRENCY_NOT_VERIFIED` block reason.
- Shopify read-only qualification now explicitly reports the missing atomic version precondition and remains blocked even if shop identity, scopes and GraphQL schema shape pass. This prevents a false-positive provider qualification.
- Focused regression: **24 passed**. Full backend regression: **310 passed, 1 skipped**. Python compileall and `git diff --check` passed. Frontend build remains valid from Phase 5.30 (1,584 modules transformed; no frontend files changed in Phase 5.31).
- API and worker rebuilt and redeployed. API health healthy; dashboard HTTP 200; DB remains `20261224_0016 (head)`; all five containers running and RabbitMQ healthy. Runtime confirms Shopify writes disabled, capability not admitted, atomic concurrency unverified.
- No migration, live provider write, credential disclosure, volume reset, Git commit or push. Details: `PHASE5_31_ATOMIC_CONCURRENCY_ADMISSION.md`.


## Phase 5.32 — Provider write-readiness visibility

- Added `GET /api/v1/write-readiness` to expose per-provider/entity read support and all five independent write-admission gates.
- The response includes stable policy version/hash and a machine-readable block reason; it contains no credentials or tenant records.
- Read capability is shown separately from write admission so a read-only connector cannot be mistaken for a writable integration.
- Current expected state: zero provider/entity pairs admitted for writes. Shopify Product remains blocked; WooCommerce, ERPNext, SAP S/4HANA, HubSpot and Salesforce remain unadmitted until their write adapters and required provider/tenant/concurrency qualifications exist.
- Regression coverage added in `backend/tests/test_write_readiness_api.py`.
- This is an observability/API increment only; it does not enable provider writes or change database state.


## Phase 5.33 — Dashboard write-readiness visibility

- Integrations view now fetches `GET /api/v1/write-readiness` and displays read support plus all five independent write gates for each provider/entity pair.
- A manual refresh re-queries readiness; blocked states show the exact machine-readable reason returned by the API.
- This is an observability-only dashboard feature. It does not expose credentials, alter approvals, or enable writes.

### Phase 5.32–5.33 verification

- Backend regression suite: **311 passed, 1 skipped**.
- Python compileall: passed.
- Frontend TypeScript + Vite production build: passed (**1,584 modules transformed**).
- `git diff --check`: passed; Git emitted only existing LF-to-CRLF working-copy notices.
- API health: healthy; dashboard HTTP 200; database revision remains `20261224_0016 (head)`.
- API runtime reports `write_admitted_count=0`; all five containers remain running and RabbitMQ is healthy.


## Phase 5.34 — SAP OData V2 conditional-write transport primitive

- Added an isolated SAP OData V2 transport primitive that fetches a CSRF token, retains the SAP session cookie, and sends the approved ETag unchanged in the `If-Match` header for a PATCH request.
- HTTP 412/428 and other 4xx responses are rejected; transport ambiguity after dispatch and successful responses without a resulting ETag are reported as `unknown`, never success.
- Service roots require HTTPS and an operator-approved exact host. Entity paths are restricted to a single OData entity/key path. Redirects are disabled.
- Added mock-transport tests for CSRF/session handling, exact ETag forwarding, stale ETag rejection, missing CSRF token, ambiguous network outcome, wildcard ETag rejection, and host/path restrictions.
- **Not registered as a live workspace write adapter.** SAP's public Business Accelerator Hub sandbox remains read-only. Exact customer API/entity write semantics, payload schema, tenant authorization, and read-back reconciliation still require qualification. No capability gate or execution flag was enabled.
- Official SAP documentation describes conditional updates with ETags and `If-Match`; exact behavior remains API/entity-specific.

### Phase 5.34 verification and deployment

- New SAP conditional transport tests: **6 passed**.
- Full backend suite in the rebuilt API image: **317 passed, 1 skipped**.
- Python compileall and `git diff --check`: passed (only Git LF-to-CRLF notices).
- API image rebuilt and API container recreated successfully; API health is healthy.
- Dashboard returned HTTP 200; all five services are running and RabbitMQ is healthy.
- Runtime write-admission count remains **0**. No provider write was dispatched and no database migration was required.


## Phase 5.35 — SAP workspace-bound conditional-write adapter foundation

- Added an immutable, operator-supplied SAP OData V2 entity profile binding one
  canonical entity to one service root, exact approved hostname, workspace
  tenant/account identifier, verified target-schema fingerprint, entity set,
  key field, and explicit writable-field allowlist.
- Added a workspace-bound adapter implementing the shared
  `DestinationWriteConnector` protocol. It checks workspace/connection/tenant
  identity, exact target-schema hash, record-key syntax, and payload field
  allowlists before invoking the SAP transport.
- Extended the transport with server-injected SAP authentication headers and
  a bounded OData V2 entity read-back path that extracts the new ETag and
  verifies the returned entity key.
- Read-back values are filtered to the profile key and approved writable fields;
  the shared reconciliation contract verifies the provider receipt, version,
  identity and exact requested values.
- The adapter is deliberately not registered in the default connector factory
  and the SAP SDK manifest still advertises read-only capability. The current
  public SAP sandbox remains read-only; no credentials, customer tenant,
  execution route or production write capability were enabled.
- The adapter requires a trusted factory to resolve credentials from the
  workspace secret store and construct a profile from verified API/entity
  metadata. The controlled execution endpoint is still Shopify-specific; SAP
  execution routing remains future work.
- Focused tests cover tenant binding, schema fingerprint, key/path safety,
  payload allowlisting, auth-header forwarding, CSRF/cookie handling,
  If-Match, stale/ambiguous outcomes, ETag read-back and shared reconciliation.


### Phase 5.35 final verification — 26 December 2026

- Focused SAP transport + workspace adapter tests: **13 passed**.
- Full backend regression: **324 passed, 1 skipped** in 69.38 seconds.
- Python compileall and `git diff --check`: passed (only existing Windows LF-to-CRLF notices).
- Docker Desktop process is running, but WSL `Ubuntu-24.04` and `docker-desktop` were still stopped and the Linux engine pipe was unavailable. API/dashboard runtime checks and container deployment could not be verified.
- No database migration, live SAP/Shopify write, credential change, Docker volume reset, Git commit or push.
- Details: `PHASE5_35_SAP_WORKSPACE_CONDITIONAL_WRITE_ADAPTER.md`.


## Implemented on 26 December 2026 — Phase 5.36 provider-neutral connector conformance

- Added a deterministic, in-memory read-only sandbox connector under backend/tests/support. It exercises contacts/products, bounded offset pagination, schema metadata discovery, and workspace/connection/account binding.
- The sandbox performs no network requests, reads no credentials, and is deliberately excluded from the production connector registry.
- Added a reusable pytest ConnectorConformanceCase and ReadConnectorConformance suite. Provider test modules can subclass it and supply adapters built with mocked transports or authorized development tenants.
- The suite verifies manifest/context/adapter identity, declared read capability, external account identity, rejection of foreign workspace/connection contexts, bounded pages, cursor progression and termination, declared schema discovery, and declared webhook/write interface contracts.
- The conformance suite does not call destination write methods and does not grant execution authorization.
- Updated UNIVERSAL_CONNECTOR_SDK.md and README.md to reflect the active provider-neutral architecture and active workspace adapter status rather than removed legacy integrations.
- Focused conformance + SDK tests: **17 passed**.
- Full backend regression: **246 passed** in 59.05 seconds.
- Python compileall: passed. git diff --check: passed; Git emitted existing LF-to-CRLF working-copy notices only.
- No frontend files changed, so no frontend build was necessary. No database migration, Docker rebuild/redeployment, live external API call, credential change, provider mutation, Git commit or push was performed.
- Details: PHASE5_36_PROVIDER_NEUTRAL_CONNECTOR_CONFORMANCE.md.



## Phase 5.37 — Generic REST OAuth2 client-credentials authentication

- Extended the existing Generic REST adapter with OAuth2 `client_credentials` authentication; no duplicate connector engine was introduced.
- Client ID and secret are resolved through the existing workspace-scoped encrypted credential store. Optional scopes and a relative token path are non-secret connection configuration.
- Token exchange is restricted to the same exact operator-allowlisted HTTPS host as the API; absolute/cross-host URLs, redirects, query/fragment, traversal and encoded paths are rejected.
- Token HTTP client disables environment proxies and redirects, bounds token responses to 64 KiB, validates Bearer access-token syntax and expiry values and caches tokens in adapter memory with an async refresh lock and early-expiry buffer.
- OAuth2 access tokens are attached only to the corresponding read request. Generic REST remains read-only, GET-only, and advertises only read/schema-discovery capabilities. No write path was enabled.
- Focused Generic REST tests: **35 passed** (including existing workspace, pagination, response-size, schema and security tests plus OAuth2-specific tests).
- Test environment initially lacked pytest-asyncio, asyncpg, aio-pika and aiosqlite despite these being declared project requirements; the missing packages were installed in the active Python environment to run the focused tests. No application dependency manifest was changed.
- No database migration, live provider API call, credential change, Docker deployment, Git commit or push was performed.
- Details: `PHASE5_37_GENERIC_REST_OAUTH2_CLIENT_CREDENTIALS.md`.

## Phase 5.38 — Provider-neutral destination-writer resolution (implementation increment 1)

- Added a dedicated workspace destination-writer factory. It requires a trusted connector manifest to declare read, write, idempotent-write, source-version and optimistic-concurrency capabilities, and to explicitly support the requested entity.
- The factory rejects read-only providers before adapter construction, verifies the shared destination-write protocol, and binds the adapter to the exact workspace, connection, provider and external account.
- Updated controlled execution to use the dedicated destination-writer factory. A generic read adapter can no longer be treated as a destination writer.
- Added Shopify Product staging-contract fields and deterministic default Shopify mappings for product title and first-variant SKU. Product/variant IDs are not silently substituted for SKU.
- Added Shopify updatedAt snapshot capture and revalidation to payload preview and safety-check flows; Shopify pagination-completeness metadata is recognized.
- Restored missing Shopify/SAP settings fields with safe defaults; Shopify write enablement remains false by default.
- Removed accidental file-reading header text from 21 tracked source, test and script files. Replaced obsolete tests for removed legacy webhook/SAP preview paths with tests for the active event pipeline and semantic mapping API.
- Focused execution, connector SDK, writer-resolution, mapping and authorization tests passed.
- Full backend regression: **292 passed, 1 skipped**. Python compileall and git diff --check passed.
- No provider writer is registered or admitted yet. Shopify remains blocked by its unverified atomic concurrency precondition; SAP remains unqualified for live workspace execution. No provider mutation was performed.
- This is the first implementation increment, not completion of the whole write-integration milestone. Next: register and qualify a concrete provider writer against the shared execution route, including real provider schema, tenant binding, conditional concurrency, idempotency and read-back reconciliation.
- No database migration, live provider API call, Docker deployment, Git commit or push was performed.
