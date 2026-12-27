# Phase 5.27 — Controlled execution uses the provider-neutral source provider write contract

Date: 24 December 2026

## Objective

Replace the legacy source provider-specific execution call in the controlled execution
endpoint with the Phase 5.25 DestinationWriteConnector protocol, without
bypassing the existing approval, freshness, idempotency, lock or kill-switch
controls.

## Implemented

- The controlled execution endpoint now requires the workspace connector to
  satisfy the runtime DestinationWriteConnector protocol before dispatch.
- It verifies provider, workspace and target connection binding against the
  selected workspace-owned IntegrationConnection.
- It canonical-hashes the exact staging payload and rejects it unless the
  result equals the operation's already-approved payload_hash.
- It constructs an immutable DestinationWriteRequest with operation,
  workspace, connection, provider, entity, record, idempotency key, exact
  payload hash, expected source provider updatedAt, mapping profile hash and a
  deterministic versioned source provider product write-schema fingerprint.
- The request is committed in the durable attempt ledger before provider
  mutation. The existing database target mutex is acquired before dispatch.
- It dispatches through apply_destination_write, obtains a fresh provider
  read-back after an accepted receipt, and uses reconcile_destination_write
  as the only path to a succeeded result.
- Unknown/rejected outcomes, identity mismatch, version mismatch and missing
  or mismatched read-back never become success. No automatic retry was added.
- Existing two-person approval, separation of duties, expiry, five-minute
  freshness, operation/preview fingerprints, idempotent attempt reservation,
  source provider kill switch and target lock remain in force.
- Added integration coverage using a contract-conforming fake connector;
  verifies one mutation, read-back verification, schema/mapping fingerprints
  in the durable attempt result, and duplicate replay without a second write.

## Explicit boundary / subsequent hardening

Phase 5.27 initially recorded the source provider adapter schema fingerprint in the
attempt. Phase 5.28 subsequently added a persisted, preview-derived
`target_schema_hash` to authorization records and bound it across operation,
preview, approval, execution request and audit. The adapter's own versioned
field allowlist remains separately recorded as `adapter_contract_hash`.
The universal safety workflow still marks its candidates review-only while
provider schema verification and universal execution are not enabled.

- The source provider write kill switch remains default-off.
- No live source provider tenant was accessed and no provider business record was
  written during tests.
- No database migration, volume reset, Git commit or push was performed.

## Verification

- Focused approval/execution, source provider adapter, shared contract and lock tests:
  27 passed.
- Full backend regression: 295 passed, 1 skipped.
- Python compileall passed.
- Frontend TypeScript/Vite production build passed (1,584 modules transformed).
- git diff --check passed (Git displayed existing Windows LF-to-CRLF notices).

## Next milestone

Phase 5.28 — Persist and approve target schema fingerprints, including
migration/backfill policy, approval request/decision comparisons, stale
approval invalidation and regression coverage. Do not enable source provider writes
globally until a separately authorized development-store qualification and
operational rollback review are complete.