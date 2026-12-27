# SyncCore Phase 3.1 — Deterministic Semantic Mapping Foundation

Status: implemented and verified locally on 17 December 2026.

## Goal

Create a platform-neutral product data contract and deterministic field-mapping foundation. This milestone deliberately uses no AI, machine learning, LLMs or fuzzy semantic matching.

## Technology choices

- Python: mapping and transformation logic.
- Pydantic v2: typed canonical data contracts and validation.
- PostgreSQL/SQLAlchemy: planned persistence for schemas, mapping rules, approvals and versions in a later milestone.
- Python Decimal: exact decimal handling for prices and quantities.
- pytest: regression tests.

No new runtime dependency is required for this foundation.

## Canonical Product v1

The initial model separates:

- Provider source reference.
- System-specific identifiers: destination provider material number, destination provider API product ID, external ERP application item ID and source provider product ID.
- Product attributes: name, description and SKU.
- Inventory concepts: on-hand, reserved and available quantities, with unit/location context.
- Pricing concepts: sales price and cost price, each with its own currency.

A platform-generated product ID is not treated as a SKU. A cost/material price is not treated as a sales price. On-hand, reserved and available stock are separate concepts.

## Deterministic mapping behavior

1. Provider-specific rules match exact source paths.
2. Only approved rules write values into the canonical model.
3. Transformations are explicit and limited to configured operations.
4. Unknown concepts, duplicate rules, conflicting values and invalid transformations are reported.
5. Unapproved stock and price mappings are reported for human review and are not applied.
6. No fuzzy matching or AI inference occurs.

## Curated example rules

Approved examples:
- destination provider Material Number → destination provider-specific material identifier.
- destination provider Product → destination provider-specific API product identifier.
- destination provider Material Description → product name.
- external ERP application Item ID → external ERP application-specific item identifier.
- external ERP application Display Name → product name.
- source provider Product ID → source provider-specific product identifier.
- source provider Title → product name.
- source provider SKU → product SKU.

Pending approval:
- destination provider Plant Stock → on-hand quantity (requires stock type, plant/location and unit confirmation).
- destination provider Material Price → sales price (not assumed to be a selling price).
- external ERP application Location Quantity → on-hand quantity (requires quantity type, location and unit confirmation).
- external ERP application Sales Price → sales price (requires currency, price-level and effective-date context).
- source provider Inventory → available quantity (requires explicit quantity type and location context).
- source provider Price → sales price (requires currency and price context).

These field labels are curated examples based on the SyncCore design discussion. They are not a claim that every provider API returns these exact labels. Connector-specific schema discovery and verified API field paths remain a later task.

## Verification

- Full backend test suite on 17 December 2026: 75 passed, 1 skipped.
- New semantic-mapping regression tests: 14.

Run from the backend directory:

    .venv\Scripts\python.exe -m pytest tests -q

The automated tests cover:
- Versioned concept lookup and duplicate concept rejection.
- Shared canonical product names across providers while keeping IDs separate.
- Pending/ambiguous stock and price fields.
- No fuzzy matching.
- Explicit decimal conversion.
- Nested source paths.
- Conflicts, duplicate rules, unknown concepts and unapproved mappings.

## Not included yet

- Database persistence or multi-tenant mapping-rule storage.
- Provider API schema discovery.
- Administrator mapping approval UI.
- Unit and currency conversion.
- Mapping API endpoints and frontend integration.
- Automatic bidirectional synchronization.

These are subsequent milestones; this foundation does not enable business-system writes.