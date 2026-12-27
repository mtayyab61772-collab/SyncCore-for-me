# Phase 5.19 — Universal multi-entity sync planning

Date: 24 December 2026

## Objective

Extend the workspace sync planner beyond the original provider-to-provider Product v1 path, while keeping planning read-only and keeping the existing Product v1 behavior compatible.

## Implemented

- Added an explicit provider/entity read-capability matrix to the workspace planning API. A request is accepted only when both verified workspace connections expose the selected canonical entity.
- Added a provider-neutral universal planning service backed by the existing canonical entity registry and deterministic universal mapping engine.
- Planning reads a bounded page from each provider (maximum 50 records per side) and applies only the latest explicitly approved workspace mapping rule per source field.
- The Product v1 provider-to-provider combination retains its existing exact-canonical-SKU planner and legacy response shape.
- Other enabled combinations use universal canonical mappings. Product identity remains SKU-only; other entities use only their declared canonical identity-candidate fields (for example, Contact email and Company domain).
- Identity values are compared only when both sides map to the same canonical identity field. Email and DNS domain values are case-insensitive; other identity values are exact after trimming.
- Duplicate source or target identity candidates are blocked. Incomplete provider samples remain marked incomplete. No match is inferred from names or provider-specific record IDs.
- Every universal identity candidate is marked for human review. Universal plans remain in `needs_review` and cannot authorize execution.
- Workspace sync runs and per-record review events are stored using existing tables. No database migration was required.
- Added the Universal Sync Planner dashboard panel with connection/entity capability filtering, bounded-plan controls, review-candidate output, and recent workspace run history.

## Enabled read-planning matrix

| Provider | Canonical entity keys |
|---|---|
| source provider | `product`, `sales_order` |
| WooCommerce | `product`, `sales_order` |
| ERPNext / Frappe | `product`, `contact`, `company`, `customer`, `supplier`, `address`, `location`, `warehouse`, `inventory_balance`, `sales_order`, `purchase_order`, `shipment`, `invoice`, `payment`, `employee` |
| HubSpot | `contact`, `company` |
| destination ERP public sandbox | `product`, `sales_order`, `inventory_balance` |

The dashboard presents only the intersection for the selected source and target. This table describes implemented read paths used by the planner, not provider write support or guaranteed availability of every field in every customer tenant.

## Verification

- Universal planner unit tests cover exact identity candidates, duplicate candidates, missing identity fields, incomplete samples, and Product SKU-only matching.
- Workspace API test covers HubSpot → ERPNext Contact planning, persisted run history, review event metadata, unsupported entity rejection, and the guarantee that both connections remain sync-disabled.
- Full backend regression after this phase: **245 passed, 1 skipped**.
- Python `compileall` passed.
- Frontend TypeScript/Vite build and active-container deployment are verified separately in the development status log.

## Explicit limits

- This phase creates read-only plans; it does not create, update, delete, or reconcile records in provider systems.
- Universal matches are review candidates, not final identity decisions or write authorization.
- Users must discover source fields and create/approve explicit source and target mapping rules. No default/fuzzy/AI mapping is silently applied for the new multi-provider flows.
- Current event-to-sync route creation and trigger routing remain Product v1-only for source/destination providers. This phase does not enable universal event-triggered sync.
- source provider, WooCommerce, ERPNext, HubSpot, and destination provider access remains governed by each adapter's existing read-only boundaries; destination provider is the public read-only sandbox.
- No real merchant/ERP/CRM tenant was used by the new mocked API tests. Production tenant qualification and field-level mapping validation remain necessary.
- No provider write was performed, no customer business record was changed, and no Git commit or push was performed.