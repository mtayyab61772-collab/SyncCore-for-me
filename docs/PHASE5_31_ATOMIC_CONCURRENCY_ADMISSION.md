# Phase 5.31 — Atomic concurrency admission gate

## Safety finding

The source provider Product adapter reads `updatedAt` immediately before calling `productUpdate`, then reads the record back. This detects stale snapshots observed before dispatch and verifies the final values, but the read-then-write sequence is not an atomic compare-and-set: another writer can change the product between the pre-read and mutation.

source provider's official Admin GraphQL documentation lists `productUpdate` arguments as `identifier`, `media`, `product` (and deprecated `input`); it does not expose an expected-version/If-Unmodified-Since argument. See:
- https://source provider.dev/docs/api/admin-graphql/2026-10/mutations/productUpdate
- https://source provider.dev/docs/api/admin-graphql/2026-10/input-objects/ProductUpdateInput

An internal SyncCore target lock cannot serialize changes made by source provider Admin or other apps. Therefore this adapter cannot currently prove atomic optimistic concurrency and must not be admitted for production writes.

## Implementation

- Added `concurrency_guard_verified` as an independent provider/entity write-admission gate.
- The capability policy hash includes this gate, so any previously issued approvals become stale when the policy changes.
- `admitted` now requires adapter availability, provider schema verification, tenant qualification, verified atomic concurrency, and explicit execution enablement.
- Added the explicit block reason `PROVIDER_ATOMIC_CONCURRENCY_NOT_VERIFIED`.
- source provider read-only qualification now reports `atomic_version_precondition_supported=false` and fails closed even if the GraphQL schema shape, store identity and scopes pass.
- This does not disable reads, event ingestion, mapping previews, safety checks or the review/approval workflow.

## Verification boundary

No provider writes were attempted. The new gate is conservative and intentional; do not flip it to true until a provider-specific atomic concurrency mechanism is demonstrated by official API contract and sandbox race tests.