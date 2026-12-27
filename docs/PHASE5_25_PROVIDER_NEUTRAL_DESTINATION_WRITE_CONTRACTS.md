# Phase 5.25 — Provider-neutral destination write contracts

Date: 24 December 2026

## Objective

Define a strict common contract for future destination adapters without opening
the universal execution path or weakening the existing source provider/Product controls.

## Implemented

- Added `DestinationWriteRequest`, bound to the workspace, connection, provider,
  canonical entity, exact provider record ID, operation ID and idempotency key.
- The request carries the exact destination payload SHA-256, target-schema hash,
  mapping-profile hash and expected provider version. Payload hashes are
  recomputed and checked when the immutable request envelope is created.
- Payload validation rejects non-JSON values, non-finite numbers, empty payloads,
  invalid provider/entity keys, malformed fingerprints and missing version
  preconditions.
- Added explicit provider receipt states: accepted, rejected and unknown.
  Receipt identity must match the originating provider/entity/record/key.
- Added fresh `ProviderReadback` and reconciliation result contracts.
- Reconciliation requires an accepted receipt, the same provider/entity/record,
  matching receipt/read-back version when supplied, and exact equality for every
  requested payload field (including nested fields). Missing or mismatched
  values remain reconciliation_required; identity mismatches are separately
  identified.
- Added the runtime-checkable `DestinationWriteConnector` protocol. A
  write-capable SDK plugin must implement both
  `apply_destination_write` and `read_back_destination_record`.
- Hardened connector manifests: declaring `write` now requires `read`,
  `idempotent_write`, `source_version` and `optimistic_concurrency`.
  The registry rejects a read-only adapter advertised as write-capable.

## Safety boundary

- This phase adds contracts and admission checks only. It does not call provider
  APIs, dispatch execution jobs, add write routes, or enable any provider write.
- The existing Phase 5.24 universal operation remains blocked by the existing
  execution API. No universal operation can become executable from a staging
  preview or this contract alone.
- The separate source provider Product writer, its default-off setting, scope checks,
  snapshot precondition and read-back behavior are unchanged.
- No database migration, schema change, credentials change, Docker volume
  change, Git commit or Git push is part of this phase.

## Verification

- Focused contract and connector SDK tests cover payload fingerprint mismatch,
  required provider versions, non-JSON values, receipt/read-back identity,
  nested field equality, version mismatch, missing read-back, unknown/rejected
  provider outcomes, manifest guarantees and runtime protocol admission.
- Focused contract + connector SDK tests: 18 passed; related target-version
  fingerprint regression set: 24 passed.
- Full backend regression: 293 passed, 1 skipped; Python compileall passed.
- Frontend TypeScript/Vite production build passed (1,584 modules transformed).
- API and worker Docker images rebuilt; only those two containers were recreated.
  API /health returned healthy, dashboard returned HTTP 200, and PostgreSQL,
  RabbitMQ (healthy) and Redis remained running without recreation.
- See `DEVELOPMENT_STATUS.md` for the complete verification and production boundary.

## Next safe milestone

Adapt the existing guarded source provider Product adapter to the new protocol while
keeping the kill switch and execution gate closed. Then qualify additional
provider/entity adapters only against authoritative provider write schemas,
documented idempotency behavior, conditional-version support and sandbox
read-back tests. Do not infer write support from a provider's read capability.