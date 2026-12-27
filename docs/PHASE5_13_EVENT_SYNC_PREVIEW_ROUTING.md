# Phase 5.13 — Workspace event-to-sync preview routing

## Goal

Connect the normalized workspace event pipeline to SyncCore's existing synchronization planner. This phase introduces explicit workspace-owned routes and durable, idempotent preview triggers. It does not create a second execution engine.

## Delivered

- Added `workspace_event_sync_routes` to bind one verified source connection to one verified target connection for Product v1.
- Added `workspace_event_sync_triggers` to persist one trigger per integration event and configured route. A unique event/route constraint makes broker redelivery idempotent.
- Extended the RabbitMQ worker to evaluate matching workspace routes after validating the normalized event envelope. The worker records a preview trigger only; it performs no provider read or write while consuming the message.
- Added owner/admin route management APIs:
  - `GET /api/v1/workspaces/{workspace_id}/event-sync-routes`
  - `POST /api/v1/workspaces/{workspace_id}/event-sync-routes`
  - `PUT /api/v1/workspaces/{workspace_id}/event-sync-routes/{route_id}`
- Added event trigger inspection and read-only plan APIs:
  - `GET /api/v1/workspaces/{workspace_id}/events/{event_id}/sync-triggers`
  - `POST /api/v1/workspaces/{workspace_id}/events/{event_id}/sync-triggers/{trigger_id}/plan`
- The plan endpoint reuses the existing workspace sync planner, workspace credential resolver, deterministic mapping rules, bounded provider reads, and workspace run/event audit trail.
- Added dashboard controls to define/enable/disable routes, inspect recent workspace event metadata and create a read-only preview from an event trigger.
- Added additive Alembic revision `20261221_0013`. The revision detects tables that may already exist because the initial bootstrap migration creates the current SQLAlchemy metadata.

## Deliberate limits

- This implementation supports Product v1 route triggers only.
- Route endpoints currently admit source provider and destination ERP workspace connections only, and both ends must remain verified/connected. The shared destination provider public sandbox is read-only.
- An event is used as a signal to request the existing bounded catalogue plan; the event payload is not directly treated as a complete source-of-truth record and is not transformed into a destination request body.
- A trigger is not approval to execute a write. A read-only plan remains subject to destination payload validation, fresh safety checks, two-person authorization and the existing controlled execution gate.
- Generic REST, partial inventory connector partial support and other CRM/ERP/WMS/SCM/TMS connectors are not silently promoted to write-capable by this phase.
- No external customer business records are created, updated or deleted.

## Verification

- Focused regression command:
  `pytest -q tests/test_event_sync_routing.py tests/test_workspace_event_sync_api.py tests/test_alembic_migrations.py tests/test_event_processing.py tests/test_event_worker_dispatch.py`
- Result after migration compatibility fix: **13 passed**.
- Python compileall passed before the focused test run.
- Full backend regression: **190 passed, 1 skipped**.
- Frontend production build: `tsc -b && vite build` succeeded (1,581 modules transformed).
- Live deployment: API and worker images rebuilt and containers recreated; PostgreSQL migration `20261221_0013 (head)` applied.
- Live API health: HTTP 200. Dashboard: HTTP 200. Event broker connected, outbox pending count 0, and main/dead-letter consumer counts present.
- Live PostgreSQL smoke: one enabled source provider-to-destination provider Product v1 route created one durable trigger; repeated delivery created zero additional triggers. Temporary smoke records were deleted. Provider writes: 0.
- These checks verify this preview-routing milestone, not production readiness of all providers or automatic write execution.