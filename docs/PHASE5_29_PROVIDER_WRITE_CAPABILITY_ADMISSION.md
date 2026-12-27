# Phase 5.29 — Provider/entity write capability admission gate

Date: 24 December 2026

## Objective

Prevent live writes from being dispatched merely because a connector happens
to implement DestinationWriteConnector. Require an explicit, independently
maintained provider/entity admission policy in addition to the operator
kill switch and two-person approval.

## Implemented

- Added immutable DestinationWriteCapability policy entries with four
  independent gates: adapter_available, schema_verified, tenant_qualified
  and execution_enabled. All four must be true for admission.
- Kept read capability and write capability separate. A provider appearing in
  UNIVERSAL_SYNC_READ_MAP does not imply write admission.
- source provider Product is currently adapter_available=true but
  schema_verified=false, tenant_qualified=false and execution_enabled=false.
  All other provider/entity write pairs currently fail closed as
  PROVIDER_WRITE_ADAPTER_UNAVAILABLE.
- Controlled execution now blocks before credential resolution or connector
  construction when provider/entity admission is false, even if the operator
  source provider kill switch is manually true.
- Added deterministic SHA-256 capability policy fingerprint over provider,
  entity, adapter/schema/tenant/operator states and policy version.
- Added nullable write_capability_hash to two-person authorization records
  through Alembic revision 20261224_0016. New requests bind the capability
  fingerprint; decision and execution revalidate it. Policy changes stale
  pending approvals and invalidate old approvals before dispatch.
- The policy hash is included in the execution attempt key and durable result,
  so a capability-state change cannot silently reuse a previous attempt key.
- Legacy approvals with null capability hashes fail closed.
- Added unit and API regression for blocked unqualified writes, no connector
  construction, policy fingerprint changes, and approval invalidation.

## Safety boundary

- No provider/entity is admitted for live writes in this release.
- source provider remains blocked until a verified provider schema, authorized
  development-tenant qualification, and operational enablement review pass.
- Operator kill switch remains default-off and is not changed.
- No live provider write, customer data mutation, Git commit or push.

## Verification

- Focused approval/capability/migration tests: 22 passed.
- Full backend regression: 303 passed, 1 skipped.
- Python compileall and git diff --check passed.
- Production database migrated from 20261224_0015 to 20261224_0016 (head).
- API health healthy; approval and execution routes present; dashboard HTTP 200.
- Runtime confirmed source provider write switch false and source provider Product capability
  denied with PROVIDER_SCHEMA_NOT_VERIFIED. All five Compose services running.

## Next milestone

Phase 5.30 — qualify source provider Product against actual provider schema and an
authorized development tenant. Only after schema compatibility, scope checks,
concurrency semantics, idempotency/retry behavior, read-back and rollback are
demonstrated should the policy entry be eligible for a separate enablement
decision. Other providers remain read-only until separately qualified.