# Phase 5.28 — Target schema fingerprint bound to two-person approval

Date: 24 December 2026

## Objective

Make the target schema fingerprint a first-class field in the two-person
execution approval record, and require the operation, stored preview,
authorization and controlled execution request to agree on that exact value.

## Implemented

- Added nullable target_schema_hash to WorkspaceSyncExecutionAuthorization.
  Nullable preserves legacy audit rows; null legacy approvals cannot pass the
  new approval/execution fingerprint checks.
- Added Alembic revision 20261224_0015. It adds the nullable column only when
  absent and does not rewrite or delete existing approval records.
- Approval requests now require a valid lowercase SHA-256 target_schema_hash
  in WorkspaceSyncOperation.metadata_json and require an exact match with
  WorkspaceSyncPayloadPreview.preview_json.target_schema_hash.
- New authorization records store the same target_schema_hash, expose it in
  the authorization API view, and include it in request/decision audit metadata.
- Approval decision revalidation compares the current operation schema hash
  and preview schema hash. If the schema changes after request, the approval
  is marked stale.
- Controlled execution now compares authorization.target_schema_hash,
  operation metadata and stored preview before creating an execution attempt.
  The immutable DestinationWriteRequest carries the approved preview's actual
  target schema hash. The source provider adapter allowlist/version is recorded
  separately as adapter_contract_hash; these are deliberately distinct hashes.
- Legacy operations without a schema fingerprint fail closed and must be
  rebuilt through a fresh schema-aware safety check before requesting approval.
- Added tests for schema hash exposure, schema change invalidation, missing
  legacy fingerprint rejection and migration head/column coverage.

## Safety boundary

- This does not enable provider writes or remove the existing review-only
  universal safety conflicts.
- source provider writes remain default-off. No real provider write was performed.
- Existing authorization rows remain intact; the new column is nullable solely
  for historical compatibility, but null is never accepted for new execution.
- No Git commit or push.

## Verification

- Focused schema/approval/migration/adapter tests: 34 passed.
- Full backend regression: 297 passed, 1 skipped.
- Frontend TypeScript/Vite production build passed (1,584 modules).
- Production database advanced from Alembic revision 20261224_0014 to
  20261224_0015 (head). API health is healthy; approval and execution routes
  are present in deployed OpenAPI; dashboard returned HTTP 200.
- Runtime `PROVIDER_WRITE_ENABLED=false` confirmed after deployment.

## Next milestone

Phase 5.29 introduced the explicit provider/entity write-capability admission
policy and approval fingerprint. Phase 5.30 performs actual provider schema
and authorized development-tenant qualification before any policy can be
considered for enablement.