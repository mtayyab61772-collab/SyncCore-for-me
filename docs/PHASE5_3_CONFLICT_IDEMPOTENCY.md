# Phase 5.3 — Conflict Detection & Idempotency Engine

**Status:** Implemented in the local project; test and GitHub publication verification pending.

## Objective

Add a deterministic safety gate between destination payload previews and any future execution layer. This phase does not execute synchronization writes.

## What is included

- Captures canonical source and target snapshot hashes for every eligible Phase 5.2 candidate.
- Captures a mapping-profile fingerprint covering source rules, target semantic rules, approved/pending destination rules, destination contract ID and contract version.
- Computes a stable logical operation key from workspace, source/target connection pair, provider/entity types and external record identities.
- Computes a content-specific idempotency key from the logical key, source/target snapshot hashes, destination payload hash and mapping-profile fingerprint. Run IDs and timestamps are deliberately excluded.
- Persists a workspace-scoped operation ledger with unique (workspace_id, idempotency_key) protection, replay counters, last-seen run and conflict codes.
- Re-reads the verified source and target connections before a safety check, then detects duplicate SKU identity, changed/missing records, incomplete samples, changed canonical snapshots, changed destination payloads and changed mapping profiles.
- Exposes workspace-scoped APIs to run checks and list operations/conflicts.

## APIs

- POST /api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/safety-checks
- GET /api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/operations
- GET /api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/conflicts

## Safety rules

- ready_for_review means a deterministic candidate passed the current safety checks. It is not write authorization.
- Repeating the same unchanged candidate returns replay_detected and increments seen_count.
- A target or source snapshot, payload, or mapping-profile change for the same logical source-to-target operation is marked as a conflict.
- Missing historical baseline values fail closed with PREVIEW_BASELINE_UNAVAILABLE.
- Only verified workspace connector read methods are called. The service does not call provider write APIs, does not dispatch jobs, and does not change sync_enabled.
- Operation rows and events store IDs, hashes, state and issue codes; credentials and raw provider records are not persisted by this phase.

## Migration

Additive Alembic revision: 20261219_0006, following 20261219_0005.

## Scope limitations

The current matching strategy remains exact canonical SKU for Product v1. source provider multi-variant products and incomplete provider samples remain review-only. The engine is not a distributed transaction coordinator and does not claim exactly-once delivery across external providers; it establishes deterministic local idempotency identity and replay/conflict detection only. Provider write contracts, authorization, execution locking, and compensating actions remain separate future work.