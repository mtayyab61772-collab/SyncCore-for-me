# NEXAFAB SyncCore — Development Status

Last updated: 17 December 2026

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

## Verified on 17 December 2026 — Phase 4.1 workspace-aware credential foundation

- Added AES-256-GCM encrypted file-backed secret storage. Secrets are stored outside PostgreSQL; database connection records retain only opaque credential references.
- Secret storage fails closed by default and can be enabled explicitly with SECRET_STORE_BACKEND=encrypted_file and a base64-encoded 32-byte SECRET_ENCRYPTION_KEY. The key and encrypted files are kept outside the Git repository.
- Added owner/admin-only credential store/rotate and revoke APIs. Request values are masked with Pydantic SecretStr, and response/validation tests verify that secrets are not echoed.
- Credential rotation creates a new reference before switching the database pointer; revocation removes the pointer and disables synchronization even if encrypted-file cleanup is temporarily unavailable.
- Added workspace-authorized credential resolution. It requires active membership and checks both workspace_id and connection_id, preventing cross-workspace connection lookup.
- Added metadata-only credential lifecycle audit records and additive Alembic revision 20261217_0003.
- Added tests for encryption, wrong-key rejection, deletion, key validation, workspace isolation, authorization, non-disclosure, rotation, revocation and audit history.
- Backend tests: 82 passed, 1 skipped. The tests and migration regression use temporary SQLite databases and in-memory/fake credentials; no live customer secrets or provider tokens were used.
- The encrypted-file backend is a local/self-hosted implementation. A HashiCorp Vault/AWS Secrets Manager adapter, external key-management integration and operational key-rotation workflow are not included.
- Shopify, SAP and Zoho connector clients still use their existing application-level configuration; they do not yet obtain credentials through the workspace resolver. Provider OAuth, token refresh and live credential verification are the next integration work. Synchronization remains disabled for newly stored credentials.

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

[executed on device: DESKTOP-4C8LBMF (268e89c4-fa17-4b03-959e-10daa79d4576)]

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
