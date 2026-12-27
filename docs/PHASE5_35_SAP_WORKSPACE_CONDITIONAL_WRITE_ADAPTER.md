# Phase 5.35 — SAP workspace-bound conditional-write adapter foundation

Date: 26 December 2026

## Objective

Move the SAP OData V2 conditional transport one layer closer to SyncCore's
workspace connector architecture without treating the public SAP sandbox or
an unqualified customer API as writable.

## Implemented

- Added `SAPODataV2WriteProfile`, an immutable operator-supplied profile for
  one canonical entity and one customer tenant. It binds the exact HTTPS
  service root/approved host, tenant account ID, entity set, key field,
  writable field allowlist, and target schema SHA-256.
- Added `SAPODataV2DestinationWriteAdapter`, which structurally implements
  the shared `DestinationWriteConnector` protocol and delegates read-side
  operations to a matching workspace-bound SAP read connector.
- Before a mutation, the adapter verifies workspace ID, connection ID,
  provider, tenant account, entity type, target schema fingerprint, record
  key syntax and every payload field against the operator allowlist.
- Extended `SAPODataV2ConditionalWriter` with server-injected authentication
  headers limited to Authorization/APIKey/X-API-Key, stricter HTTPS/service
  root checks, and fresh OData V2 entity read-back with ETag extraction.
- Read-back validates the provider entity key and filters fields to the
  approved key + writable field set. The existing shared reconciliation
  contract then checks receipt identity, resulting version and exact payload
  values.

## Deliberate safety boundary

- The adapter is not registered in the default workspace plugin factory.
- The SAP SDK manifest continues to advertise read-only capability.
- The public SAP Business Accelerator Hub sandbox remains read-only.
- A trusted server-side factory still needs to resolve workspace credentials
  and supply an independently verified tenant profile. A customer API's
  metadata, write method, ETag semantics, scopes/roles, and read-back behavior
  have not been verified against a real customer tenant.
- The controlled execution route remains Shopify-specific. SAP is not admitted
  for destination writes; no capability flag, kill switch, credential, or
  execution route was enabled.
- No database migration or live provider mutation was performed.

## Verification

- Focused SAP transport + workspace adapter tests: **13 passed**.
- Full backend regression: **324 passed, 1 skipped**.
- Python compileall: passed.
- `git diff --check`: passed; only existing Windows LF-to-CRLF notices.
- Docker Desktop process launched, but WSL `Ubuntu-24.04` and `docker-desktop`
  remained stopped and the Linux engine pipe was unavailable. API/dashboard
  runtime checks and container rebuild/deployment could not be performed.