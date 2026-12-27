# Phase 5.5 — Controlled Synchronization Execution Engine

**Status:** Implemented as a guarded execution foundation; live provider writes remain disabled.

## What is included

- Workspace-scoped execution-attempt ledger with unique attempt fingerprints.
- Owner/admin-only attempt creation and workspace-scoped attempt history.
- Revalidation of the run/operation connection pair, current two-person approval, approval expiry, five-minute safety-check freshness, payload preview status, exact SKU identity, and all approved fingerprints.
- Deterministic attempt keys. Repeating the same request returns the existing attempt rather than creating another record.
- A dry-run state that records successful internal preflight without calling a provider.
- A live-execution request state that is explicitly blocked with PROVIDER_WRITE_ADAPTER_DISABLED.
- Append-only workspace sync events for dry-run completion and blocked execution requests.
- Additive Alembic migration 20261219_0008 for workspace_sync_execution_attempts.

## API

- POST /api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/operations/{operation_id}/execution-attempts — accepts {"mode":"dry_run"} or {"mode":"execute"}.
- GET /api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/execution-attempts — lists attempts visible to active workspace members.

## Safety boundary

Phase 5.5 does not import or invoke provider write clients. Dry-run is internal only: provider_call_performed=false, writes_performed=0. A live execute request is persisted as blocked. IntegrationConnection.sync_enabled is not changed. source and destination providers write contracts/scopes are not enabled; the destination provider public sandbox remains read-only. This milestone is not a production synchronization release.

## Database migration

After verifying the backend database URL points to the intended development database and taking a backup, apply:

python -m alembic upgrade head

The new revision is additive and preserves attempt history on downgrade.

## Verification

Run the backend test suite with:

python -m pytest -q