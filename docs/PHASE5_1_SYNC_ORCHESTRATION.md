# Phase 5.1 — Workspace Sync Orchestration Foundation

Status: Implemented on 19 December 2026

## Objective

Introduce a provider-neutral, workspace-scoped planning and run ledger that coordinates the existing source provider and destination ERP read-only connectors. This milestone starts the Universal Data Synchronization Engine without enabling external business-record writes.

## Implemented

- Added `WorkspaceSyncRun` and `WorkspaceSyncEvent` persistence models.
- Added additive Alembic revision `20261219_0004` for the workspace run/event ledger. Existing legacy run tables and audit records are retained.
- Added `app/services/sync_planner.py`:
  - maps bounded source and target product samples through the existing deterministic Semantic Mapping Engine;
  - applies only workspace-persisted rules when present, otherwise uses the curated provider defaults;
  - matches records only through exact `canonical.product.sku` values;
  - reports duplicate identifiers, missing SKU mappings, invalid/pending rules, and incomplete sample pages as review conditions;
  - never matches by product name or assumes provider-specific identifiers are interchangeable.
- Added authenticated workspace routes:
  - `POST /api/v1/workspaces/{workspace_id}/sync/plans`: create a read-only product sync plan from two verified workspace connections.
  - `GET /api/v1/workspaces/{workspace_id}/sync/runs`: list runs scoped to the active workspace.
  - `GET /api/v1/workspaces/{workspace_id}/sync/runs/{run_id}`: retrieve a workspace run and its audit events.
- The API resolves each connection's own encrypted credentials and reads both providers through the existing workspace connector service.
- Run summaries and events store metadata and issue codes, not provider credentials or raw business payloads.
- The run ledger remains separate from legacy global `SyncRun` history to avoid cross-workspace exposure.

## Current planning policy

- Initial supported entity: `product`.
- Initial supported workspace providers: source provider and destination ERP public sandbox.
- Maximum page per side: 50 records.
- Identity policy: exact canonical SKU only (`exact-canonical-sku-v1`).
- A match is a candidate for human review; it is not authorization to update a destination.
- Product name, provider record IDs, and other fields are never used as fallback identity.
- A partial source or target sample prevents a confirmed exact match because additional duplicate SKUs may exist outside the fetched page.
- Plans are `preview_only`. No `upsert`, delete, create, update, automatic retry or scheduled sync execution is available in this milestone.

## Security boundaries

- Both connections must belong to the same workspace and be verified before provider reads.
- Active workspace membership is required for planning and run history.
- Connection credentials are resolved server-side from the encrypted secret store.
- `sync_enabled` is not changed.
- No source or destination business records are modified.

## Verification

- New planner/API/migration tests cover exact SKU matching, no matching by names or platform IDs, duplicate SKUs, truncated samples, workspace scoping, encrypted credential resolution and run audit persistence.
- Full backend regression suite: 96 passed, 1 skipped (run on 19 December 2026).

## Next work

- Phase 5.2: canonical transformation pipeline and destination-specific payload planning, still without writes.
- Phase 5.3: conflict detection, idempotency keys, checkpoints, retry policy and reconciliation.
- Provider write execution must remain a separate, gated milestone requiring an authorized customer tenant, explicit mapping approval, verified scopes and a reviewed write policy.