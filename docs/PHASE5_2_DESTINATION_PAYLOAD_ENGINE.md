# Phase 5.2 — Canonical Transformation & Destination Payload Engine

Status: Implemented on 19 December 2026

## Objective

Extend Phase 5.1's source/target planning foundation with a workspace-owned destination field profile and deterministic transformation layer. The layer converts a canonical Product v1 model into a strict SyncCore staging contract for review. It does not create provider API requests or send writes.

## Delivered

- Added `DestinationMappingRule` to store workspace-scoped canonical-to-destination field mappings.
- Added `DestinationMappingRuleAudit` for append-only approval/rejection history.
- Added `WorkspaceSyncPayloadPreview` for workspace-scoped, hashed preview persistence.
- Added additive Alembic revision `20261219_0005`.
- Added `app/services/destination_payloads.py`:
  - strict allow-list of canonical Product v1 source paths;
  - provider-specific staging-contract allow-list for source provider and destination ERP;
  - deterministic transforms: trim, whitespace normalization, upper/lowercase, decimal/integer conversion and explicit value maps;
  - exact destination type validation;
  - duplicate target-field detection;
  - required destination field validation;
  - SHA-256 content hash for a stable preview fingerprint;
  - execution and write flags permanently false in this layer.
- Added workspace APIs:
  - `GET /api/v1/workspaces/{workspace_id}/sync/profiles/{provider}/rules`
  - `POST /api/v1/workspaces/{workspace_id}/sync/profiles/{provider}/rules`
  - `POST /api/v1/workspaces/{workspace_id}/sync/profiles/{provider}/rules/{rule_id}/approval`
  - `POST /api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/payload-previews`
  - `GET /api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/payload-previews/{preview_id}`
- Field rules begin pending. Workspace owners/admins must approve them before they are used.
- Preview generation re-reads data through the selected workspace's verified source and target connections and their own encrypted credentials. Only exact, ready canonical SKU matches become update candidates.
- Preview JSON, status, rule IDs/issue codes and hash are persisted with workspace/run foreign keys and a run audit event.

## Provider contract boundary

The objects emitted by the payload builder are `synccore_staging_contract_not_provider_api_request`. They are **not** actual source provider GraphQL mutation inputs or destination provider OData write bodies.

### source provider staging contract

Allowed fields include `title`, `vendor`, `descriptionHtml`, `variants.0.sku` and `variants.0.price`. `title` is required in the preview contract. Actual source provider mutation version, input semantics and scopes still need independent validation before a write adapter is introduced.

### destination provider staging contract

The preview field allow-list contains `Product`, `ProductType`, `ProductGroup`, `BaseUnit` and `ProductDescription`. `Product`, `ProductType` and `BaseUnit` are required by this staging contract. These property names were informed by the current destination provider product read contract, but the preview does **not** assert that they are accepted by a write operation. The public destination provider sandbox remains read-only. A customer tenant's exact API metadata, operation, mandatory values, communication arrangement and authorization must be checked before any executable OData payload exists.

## Canonical Product v1 limitation handled

The current canonical Product v1 schema contains one product-level SKU. source provider records can have multiple variants. The source projection therefore copies a SKU into Product v1 only when exactly one variant exists. Multi-variant products are marked `MULTI_VARIANT_PRODUCT_NOT_SUPPORTED_IN_PRODUCT_V1` and require review; the first variant is never silently selected.

## Security and safety

- Destination rules are workspace-scoped and admin-approved.
- Only allow-listed canonical paths and destination paths are accepted.
- Pending/rejected rules do not generate values.
- Preview and audit reads are workspace-scoped.
- No credentials or raw provider data are put into audit event details; the preview is visible only to authorized workspace members.
- The API does not change `sync_enabled`, call a provider write method, or enable auto-sync.
- A preview candidate is not an authorization to execute a future write.

## Verification

- Added unit tests for single-variant/multi-variant projection, approved/pending rules, field allow-lists, required fields, staging payload structure and deterministic hashing.
- Added API tests for workspace field profile creation/approval, preview generation, persisted hash/event, and disabled sync state.
- Updated Alembic upgrade regression assertions for revision `20261219_0005`.
- Full backend suite: 102 passed, 1 skipped on 19 December 2026.

## Next

Phase 5.3 should build deterministic before/after diffs, destination conflict policies, idempotency keys, checkpoint/replay semantics, transient/permanent failure classification and reconciliation. Provider writes remain a distinct gated milestone after customer-tenant authority and API contract validation.