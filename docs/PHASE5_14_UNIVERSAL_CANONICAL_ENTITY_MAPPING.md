# Phase 5.14 — Universal canonical entity mapping foundation

## Purpose

Expand SyncCore's deterministic semantic mapping beyond the original Product v1 contract. This phase creates versioned, provider-neutral business entity definitions and a generic mapping engine. CRM/ERP/ecommerce/logistics connector payloads remain provider-specific; the workspace explicitly maps their fields into canonical concepts.

## Canonical entity catalog

The built-in v1 catalog contains 18 entity families:

- Product
- Contact
- Company
- Customer
- Supplier
- Address
- Location
- Warehouse
- Inventory balance
- Sales order and sales order line
- Purchase order and purchase order line
- Shipment
- Invoice and invoice line
- Payment
- Employee

Each canonical field carries a stable concept key, target path, data type, required flag, description, sensitive-data flag and optional identity-candidate flag. Product v1 retains its existing canonical paths and identifier namespaces for backward compatibility. Other entity families are namespaced under `attributes.*`, with system-specific IDs kept separately under `identifiers.*` where defined.

## Deterministic mapping engine

`backend/app/semantic_mapping/universal_engine.py` implements exact path-based transformations and validation for all registered entity types. It applies only workspace rules whose latest version is explicitly approved. Pending and rejected rules are never applied. Unknown/cross-entity concepts, invalid data types, invalid dates/currencies/URLs, conflicting target values and oversized samples are rejected or surfaced as review issues.

No fuzzy matching, AI inference, automatic cross-system record linking, or writes are performed. Candidate identity fields are returned only as review hints; identity policy is `explicit_review_only`.

The older Product v1 mapping engine remains in place for existing callers. The universal engine has a regression test proving it emits the established Product v1 paths for source provider DTOs.

## Workspace APIs

All routes require an active authenticated workspace membership.

- `GET /api/v1/workspaces/{workspace_id}/universal-mapping/catalog`
- `GET /api/v1/workspaces/{workspace_id}/universal-mapping/catalog/{entity_type}`
- `POST /api/v1/workspaces/{workspace_id}/universal-mapping/preview/{provider}/{entity_type}`
- `POST /api/v1/workspaces/{workspace_id}/universal-mapping/discover/{provider}/{entity_type}`
- `GET /api/v1/workspaces/{workspace_id}/universal-mapping/schemas`

Preview processes a supplied single provider record in memory and retrieves the workspace's latest rule version for each source path. The endpoint returns the canonical preview and validation issues; it does not persist the source record or contact the provider.

Schema discovery accepts between one and 50 bounded sample records (maximum combined serialized size 1 MiB). It persists field paths, observed JSON types, nullability, sample count and schema hash only. Sample record values are never persisted.

## Rule management

The existing semantic mapping rule API now accepts `entity_type` (defaults to `product` for compatibility) and filters rules by entity type. Creating a rule verifies that its concept belongs to the selected canonical entity contract. Rule creation remains pending by default and only an owner/admin may approve or reject it.

A newer rule version supersedes the older version for the same source path in universal previews. A pending/rejected latest version does not fall back to an older approved rule.

## Dashboard

The Workspace Connections screen now includes the Universal Entity Mapping workbench. It lets authorized workspace members select a canonical entity and provider key, inspect the entity contract, submit a sample record for schema discovery, create explicit source-to-canonical mapping rules, approve rules (owner/admin), and view canonical preview results/issues.

## Deliberate scope limits

- A canonical entity catalog is not a connector implementation. A listed entity does not imply a provider can read or write it.
- Current production workspace adapters are still limited to source and destination providers read-only (plus Generic REST read-only when an operator allowlists a host; partial inventory connector remains partial).
- No external CRM connector, external CRM connector, external ERP application, external business application, external ERP connector, external commerce connector, external commerce application, WMS, SCM or TMS production adapters were silently enabled by this milestone.
- Universal event-to-record synchronization and write execution for all entities are not yet available.
- No automatic identity matching or provider business-record writes were enabled.
- destination provider's shared public sandbox remains read-only.

## Verification

- Focused universal + existing Product v1 regression: **25 passed**.
- Full backend suite: **199 passed, 1 skipped**.
- Frontend production build: `tsc -b && vite build` succeeded (1,582 modules transformed).
- Python `compileall` completed before the full test run.
- API container deployment, OpenAPI route checks, dashboard response and final service health are recorded in the follow-up deployment section of `docs/DEVELOPMENT_STATUS.md`.

## Next required product work

1. Implement secure, tenant-isolated read/write adapters for the prioritized providers, each with provider-specific OAuth/webhook verification and pagination/rate-limit behavior.
2. Add canonical relation/reference resolution (contact↔company, order↔customer, order↔line, invoice↔payment) with explicit workspace identity keys and human review for conflicts.
3. Make event routing entity-aware and convert one normalized event record into a version-bound, mapped destination operation.
4. Execute writes only through the existing snapshot-bound two-person approval, idempotency, target-lock, kill-switch and reconciliation controls.
5. Run sandbox/customer-tenant end-to-end tests for every provider and entity before production enablement.