# Phase 5.24 — Universal snapshot-bound safety and operation ledger

Date: 24 December 2026

## Objective

Extend the existing Product/SKU safety-check workflow to the canonical multi-entity planner without changing or weakening the existing Product execution gate.

## Implemented

- Added a dedicated endpoint:
  `POST /api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/universal-safety-checks`
- Endpoint verifies the original workspace run, active membership, connected source/target connections, provider/entity capability matrix and target-schema entity type.
- Re-reads bounded source and target samples from the original verified workspace connections. Uses the centralized provider/entity read matrix and the existing credential resolver.
- Loads the latest semantic mapping rule version per provider source field for the selected entity; explicit approval states are retained in the canonical mapping result.
- Builds a deterministic cross-provider identity-candidate plan and maps both source and target records through the universal semantic mapping engine.
- Rebuilds destination staging payloads using only approved canonical-to-target rules and the operator-supplied target schema.
- Computes durable SHA-256 fingerprints for source canonical snapshots, target canonical snapshots plus provider version where available, destination staging payload, target schema and the complete source/target/destination mapping profile.
- Uses the existing `WorkspaceSyncPayloadPreview` and `WorkspaceSyncOperation` tables. Each run stores a batch preview linked to the run; operation rows reuse the existing logical operation key and content-specific idempotency key.
- Repeated checks with unchanged samples reuse the same operation row and increment `seen_count`; changed content changes the idempotency fingerprint for the same logical operation.
- Persists target provider version metadata for supported version fields (for example ERPNext `modified`, HubSpot `hs_lastmodifieddate`, source provider `updatedAt`, WooCommerce `date_modified_gmt`).
- Emits workspace audit events for each candidate and for the overall safety check.
- Added an operator target-schema editor and safety-check action to the Universal Sync Planner dashboard. Operators can adjust the supplied schema to the destination paths referenced by their approved mappings and inspect the recorded conflict codes and fingerprints.

## Fail-closed execution policy

Every universal operation is deliberately persisted with `status=conflict` and explicit conflict codes, including:
- `UNIVERSAL_IDENTITY_REQUIRES_HUMAN_REVIEW` or `UNIVERSAL_IDENTITY_NOT_UNIQUELY_RESOLVED`
- `TARGET_SCHEMA_UNVERIFIED`
- `UNIVERSAL_EXECUTION_NOT_ENABLED`

Provider mapping issues, incomplete samples, missing provider versions and invalid destination staging payloads add their own conflict codes. This phase does not convert a staging preview into provider-valid write data.

The existing controlled execution API rejects these universal operations before an execution attempt can be reserved. Regression coverage verifies HTTP 409 and confirms that no `WorkspaceSyncExecutionAttempt` row is created.

## Verification

- End-to-end SQLite API test covers HubSpot → ERPNext Contact, explicit approved source/target/destination mappings, target schema validation, exact email identity candidate, target version capture, snapshot/payload/profile fingerprints, persistent preview and operation rows, replay reuse and `seen_count`.
- The same test verifies the existing execution endpoint rejects the universal operation with HTTP 409 and no attempt record.
- Unsupported provider/entity pair is rejected before any connector read.
- Focused universal safety + planner + hash tests: **12 passed** before the final execution-rejection assertion; updated universal safety integration tests: **2 passed** after that assertion.
- Full backend regression: **279 passed, 1 skipped**.
- Python `compileall` passed.
- Frontend TypeScript/Vite production build passed (**1,584 modules transformed**).
- `git diff --check` passed; only normal Windows LF-to-CRLF conversion notices were emitted.
- API import passed; local OpenAPI contains **76 paths**, including the universal safety endpoint.

## Data and rollout

- No new database tables or columns; no migration required.
- No provider write was performed. Both connection records remain `sync_enabled=false` in regression tests.
- No live customer provider tenant was used; provider reads in the new API integration test are mocked.
- No Git commit or push was performed.

## Remaining limits

- Target schema is operator-supplied and still unverified against the live provider's writable API contract.
- Universal identity matches remain review candidates; names and provider-local IDs are not used as cross-provider identity.
- There are no universal destination write adapters, no live provider write qualification, and no universal entity execution authorization path.
- Next safe milestone: verified provider schema contracts plus provider-specific adapter contracts and sandbox contract tests, before opening any new provider/entity write path.