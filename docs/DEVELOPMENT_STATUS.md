[Reading 78 lines from start (total: 78 lines, 0 remaining)]

# NEXAFAB SyncCore — Development Status

Last updated: 6 December 2026

## Product direction

SyncCore is an existing NEXAFAB integration middleware project evolved into an SAP-focused product. SAP S/4HANA Cloud is the primary ERP integration. Shopify remains a commerce source. The architecture retains reusable connectors, canonical mapping, persistent audit history, webhook ingestion and retry infrastructure.

## Implemented

- React + TypeScript dashboard for Overview, Integrations, Shopify Products, Shopify Orders, Shopify Inventory, SAP Data, Product Mapping, Sync History and Event Processing.
- FastAPI API with Shopify reads, SAP S/4HANA Cloud sandbox reads, integration status and persistent mapping-preview history.
- Shopify Admin GraphQL connector with token caching and cursor pagination.
- SAP S/4HANA Cloud OData V2 read-only connector for Business Partners, Products and Sales Orders.
- SAP status probe and bounded collection reads.
- Platform-neutral Shopify product normalization.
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

## Remaining production milestones

1. Obtain an authorized customer SAP S/4HANA tenant and confirm its API authentication and communication arrangement.
2. Validate SAP entity fields and customer-specific product/business-partner identifiers.
3. Implement SAP write operations only for supported APIs, with idempotency, audit, retries and explicit write gates.
4. Implement inventory and sales-order flows separately after customer field mapping and permissions are validated.
5. Build a separate SAP Business One connector if target customers require it.
6. Run end-to-end tests against authorized synthetic customer data before any production launch.
