# Phase 5.8 — Snapshot-Bound Shopify Execution Integration

## Objective

Connect the approved workspace execution path to the Shopify product write adapter without weakening the existing workspace, mapping, authorization, idempotency, or operator safety controls.

## Implementation

- Shopify's existing product read response now preserves updated_at in each eligible target candidate. This adds no new planning read.
- For Shopify, the target snapshot hash now covers both the canonical target snapshot and the exact provider updatedAt value. SAP and other non-Shopify target snapshot hashes remain canonical-only.
- target_provider_version is stored on WorkspaceSyncOperation and copied to WorkspaceSyncExecutionAuthorization. Approval creation, approval decision, and execution all compare the same value.
- Additive Alembic revision 20261220_0009 adds nullable version columns. It safely checks table metadata before adding columns because the project's initial schema bootstrap creates tables from current model metadata. Legacy rows remain NULL and cannot authorize Shopify execution; they require a new preview, safety check, and approval.
- The Phase 5.5 execution route now dispatches approved Shopify product-level updates to ShopifyProductWriteAdapter only when SHOPIFY_WRITE_ENABLED=true.
- Before the mutation, the adapter verifies the exact workspace store identity, write_products scope, Shopify Product GID, and the current updatedAt against the approved value.
- The adapter then performs the allow-listed product update and a fresh read-back. A successful mutation is not reported as succeeded until read-back values match.
- Mutation transport/provider errors with uncertain outcomes, unexpected product identities, or read-back failures are recorded as reconciliation_required; SyncCore does not automatically retry them.
- The execution attempt is durably reserved before the provider call. Repeated requests for the same operation/content/capability state replay the existing attempt instead of dispatching another write. Renewing approval does not create a second attempt for the same unchanged operation. A new approval can create a retry generation only after a terminal blocked/failed attempt whose ledger explicitly records provider_write_performed=false. Succeeded, in-progress and reconciliation-required attempts cannot be retried through this path. Changing the operator kill switch from disabled to enabled creates a distinct capability-state attempt.
- Added additive Alembic revision 20261220_0010 and a PostgreSQL transaction-scoped lock row per workspace, target connection and target product. The lock is held while the adapter preflights, mutates and reconciles; other SyncCore execution attempts targeting the same product serialize behind it. Lock rows are retained; the database transaction releases the lock automatically on commit/rollback or connection loss. SQLite tests validate the unique lock-row behavior; PostgreSQL row-level serialization uses SELECT FOR UPDATE. Unsupported database dialects fail closed.
- Added workspace audit events for execution start, blocked outcomes, successful reconciliation and reconciliation-required outcomes.

## Latency considerations

- No additional Shopify read is added during planning or approval.
- The existing adapter pre-write read is reused for the version check.
- The post-write read is retained because it is necessary to verify persisted state.
- The database target mutex adds no provider request. It may make competing writes to the same product wait, intentionally preventing SyncCore write races.

## Safety boundaries and limitations

- SHOPIFY_WRITE_ENABLED remains false by default. It was not enabled during development or tests.
- No actual Shopify store or customer record was modified during this implementation.
- Automated execution is limited to Shopify product-level title, vendor and descriptionHtml fields. Variant, SKU, price and inventory writes remain unsupported by this adapter.
- SAP execution remains blocked; the shared SAP sandbox is read-only.
- The Shopify updatedAt check is not an atomic compare-and-swap. The database mutex serializes SyncCore workers, but cannot prevent an external Shopify user or application from editing the product between SyncCore's preflight read and mutation. Post-write reconciliation detects mismatched results, but cannot eliminate this external race.
- A process crash after the durable in_progress reservation may leave an attempt requiring manual reconciliation. SyncCore must not blindly retry an uncertain attempt.
- This milestone has not been validated against a real customer Shopify store. A separately approved, controlled store test is required before enabling the operator kill switch.

## Verification

- Full backend regression suite: 132 passed, 1 skipped.
- Full backend suite: 131 passed, 1 skipped.
- Frontend TypeScript/Vite production build: passed.
- Tests use temporary databases and fake provider connectors. No live Shopify write was attempted.