# Phase 5.4 — Execution Approval & Write Authorization Gate

**Status:** Implemented locally; tests and repository publication verification pending.

## Purpose

Introduce a workspace-owned two-person approval workflow for a specific, safety-checked sync operation. Approval is bound to the exact candidate fingerprints, not merely a run ID or a broad provider connection.

## Approval requirements

- The operation must be in `ready_for_review` with no conflict codes.
- The safety check must be no older than five minutes.
- The referenced destination preview must be ready and contain the exact source/target candidate and matching payload, source snapshot, target snapshot and mapping-profile fingerprints.
- The source and target connections must still exist in the same workspace and remain verified.
- Any workspace member can request approval with a documented reason.
- A different active workspace owner/admin must approve or reject the request. Requester and approver cannot be the same identity.
- Requests expire after 15 minutes. An approved gate expires after 10 minutes.
- Approval is rejected when the operation changes after request; the request is marked stale.
- An approved gate can be revoked by an owner/admin. Requests, decisions, stale transitions, expiry and revocations create append-only audit entries.

## APIs

- `POST /api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/operations/{operation_id}/authorization-requests`
- `POST /api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/authorizations/{authorization_id}/decision`
- `POST /api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/authorizations/{authorization_id}/revocation`
- `GET /api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/authorizations`
- `GET /api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/authorizations/{authorization_id}`

## Security boundary

An approved record means the internal approval gate passed for one immutable operation snapshot. It does **not** grant provider API write permissions, enable background execution, alter connection `sync_enabled`, or invoke an execution queue. Every response explicitly reports `provider_writes_authorized=false`, `execution_enabled=false` and `writes_performed=0`.

A future executor must independently revalidate authorization status, expiry, fingerprints, target connection, provider capability and provider-specific write permissions immediately before dispatch. The current destination provider public sandbox remains read-only, and source provider write operations remain disabled in this milestone.

## Database

Additive Alembic revision: `20261219_0007`, following `20261219_0006`. It adds a workspace execution authorization table and append-only authorization audit table.