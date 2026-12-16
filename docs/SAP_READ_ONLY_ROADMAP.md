[Reading 74 lines from start (total: 74 lines, 0 remaining)]

# NEXAFAB SyncCore — SAP read-only roadmap

## Operating constraint

The only available SAP environment is the public SAP Business Accelerator Hub S/4HANA Cloud sandbox. It is used for sample-data reads only. It is not a private tenant, and it does not authorize business-data writes. SyncCore must never represent a preview as a completed SAP synchronization.

## Delivered in the current implementation

- Sandbox-only SAP endpoint allowlist; the configured sandbox API key is not sent to arbitrary hosts.
- Explicit read-only metadata in connector responses and status.
- OData V2 reads for products, business partners, sales orders and material stock.
- Allow-listed expansions:
  - Products: descriptions, plant records and units of measure.
  - Business partners: addresses and roles.
  - Sales orders: items and partner assignments.
  - Material stock: plant/storage-location accounting positions.
- Collection size cap of 50 parent records.
- Dashboard tabs for the four SAP data groups, including material-stock quantities.
- Shopify-to-SAP product mapping preview using exact identifiers only.
- Existing persistent preview audit records and event history.
- SAP execute route remains hard-blocked with HTTP 409; write flags remain false.
- Automated tests and a production frontend build.

## Work that can continue without SAP write access

### 1. Canonical data and mapping profiles
Define vendor-neutral models for product, variant, unit of measure, location, inventory position, business partner, sales order, sales-order line and pricing component. Store mapping profiles separately from source records. Never assume Shopify SKU equals SAP Product/Material ID or that quantities share a unit.

### 2. Read-side reconciliation
Build read-only comparison reports for:
- Product identity, descriptions, status and units of measure.
- Product-to-plant availability and stock positions.
- Shopify inventory versus SAP material stock, but only after explicit identifier, location and unit mapping is present.
- Shopify orders versus SAP sales orders, using approved external-reference rules and line-level matching.

Unmatched or ambiguous records should be classified for review, not silently linked.

### 3. Validation and dry-run execution plans
For each candidate change, calculate a deterministic before/after diff, required-field checks, unit conversions, organization/plant resolution, duplicate checks, conflict detection and a human-readable reason. Persist a plan without dispatching a write. Add idempotency keys and replay-safe audit events.

### 4. Contract and regression tests
Use mocked SAP responses and captured, sanitized public-sandbox examples to test:
- OData V2 response parsing and paging.
- Expanded navigation properties.
- Missing, null and malformed fields.
- Decimal quantities and unit conversions.
- Duplicate identifiers and ambiguous matches.
- SAP error payloads and transient failures.
- Confirmation that every public-sandbox path remains read-only.

### 5. Customer-tenant readiness (blocked only on access)
Prepare a separate tenant profile and authentication adapter design, but do not activate it using the shared sandbox API key. A customer SAP administrator must authorize the tenant, communication arrangement, authentication method, roles/scopes and service endpoints. Then verify the actual tenant release and API contract.

## Work that cannot be honestly completed with the public sandbox

- Create, update or delete products, business partners, sales orders, inventory or material documents.
- Verify SAP-side effects of a write.
- Validate customer-specific mandatory fields, pricing procedures, tax configuration, sales areas, plants, storage locations or authorization rules.
- Certify production throughput, production error recovery or customer data parity.
- Claim SAP certification, partnership status or production readiness.

## Write-enablement gate

SAP writes remain disabled until all of the following are true:

1. A customer-owned SAP tenant is explicitly authorized for this integration.
2. A dedicated connection profile and approved authentication method are configured.
3. Relevant SAP APIs and operations are confirmed for that tenant/release.
4. Required field mappings, units, organizational data and business rules are approved.
5. CSRF-token and ETag/concurrency behavior is implemented where required.
6. Integration tests pass in an authorized non-production tenant.
7. The customer approves a controlled write test and rollback/reconciliation procedure.

Do not change `SYNC_WRITE_ENABLED` or `SAP_WRITE_ENABLED` to true as a shortcut. The execute guard must remain in place until the write adapter and authorization gates exist.
