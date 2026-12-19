# Phase 5.6 — Shopify Controlled Product Write Adapter

**Status:** Adapter implemented and unit-tested. Production execution remains disabled; no real Shopify write was attempted.

## Supported scope

- One existing Shopify Product GID per adapter call.
- Product-level fields only: `title`, `vendor`, and `descriptionHtml`.
- Uses the Admin GraphQL `productUpdate` mutation with the API-version-compatible `identifier` and `product` arguments for the project's Shopify API version (2026-10).
- Checks the app's granted `write_products` scope before attempting an update.
- Reads the product immediately before update and compares its `updatedAt` with the approved snapshot timestamp. A mismatch blocks the write and requires a fresh safety check.
- Validates the returned Product GID and sanitizes provider user errors.

## Explicitly unsupported

- Variant SKU and price updates (these require a separate variant mutation and scope review).
- Inventory quantities and location changes.
- Product creation/deletion, bulk operations, publishing, tags, media, metafields, and arbitrary GraphQL fields.
- Automatic retry of mutation requests. A network timeout after a mutation may have an unknown outcome; reconcile by reading the product before any operator-approved retry.

## Safety gates

- `SHOPIFY_WRITE_ENABLED` defaults to `false` in application settings.
- The adapter is not connected to the Phase 5.5 execution endpoint in this milestone. The endpoint continues to record live execution requests as blocked.
- A read-before-write timestamp check is not an atomic compare-and-swap. A concurrent edit can still occur between the read and mutation; this adapter must not be treated as a complete concurrency guarantee.
- Actual writes require a separate activation decision, verified store identity, app/user product-update permission, the `write_products` scope, a verified customer/development store, and an explicit operator-authorized test plan.

## Official Shopify API reference

- `productUpdate`: https://shopify.dev/docs/api/admin-graphql/2026-10/mutations/productUpdate
- The mutation requires `write_products` and the user must have permission to update products. It does not update variants; variant price/SKU changes require a separate API operation.

## Tests

- Adapter allowlist and staging-contract translation.
- Default-off kill switch.
- Missing write scope and stale snapshot rejection.
- Connector GraphQL mutation shape, user-error sanitization, and product identity validation.

Run: `python -m pytest -q` from the backend directory.