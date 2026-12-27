# Phase 5.17 — WooCommerce workspace-isolated read-only connector

## Implemented

- Added a WooCommerce REST API v3 adapter implementing the shared SyncCore read-connector and schema-discovery contracts.
- Registered WooCommerce as a workspace-connection provider with multi-account isolation; changed the connector catalog status from planned to read_only.
- Added workspace connection validation for an HTTPS store URL and a matching external account hostname.
- Uses workspace-scoped encrypted consumer_key / consumer_secret credentials through the existing secret-store resolver. Credentials are applied as HTTP Basic Auth over HTTPS; they are not placed in query strings or connection configuration.
- Connection verification performs a bounded GET request against the products endpoint.
- Bounded GET reads support products and orders only, page/per_page pagination (page size capped at 100), and WooCommerce pagination response headers.
- Security boundaries include HTTPS-only configuration, rejection of URL credentials/query/fragment/non-default ports/IP literals and local-only hostnames, DNS checks that fail closed for non-public addresses, redirects disabled, proxy environment use disabled, bounded timeout, and a streamed 5 MiB response cap.
- Added source schema discovery for products/orders, inspecting no more than ten records. The shared schema inference persists structural field paths/types and hashes, not source sample values.
- Extended the workspace schema-discovery API and dashboard action to WooCommerce.
- Added provider registration, adapter behavior, security, pagination, workspace isolation and API-lifecycle tests.

## Verification on 24 December 2026

- Full backend suite: **219 passed, 1 skipped**.
- Focused WooCommerce lifecycle and adapter tests: **11 passed**.
- Python compileall passed.
- Frontend TypeScript/Vite production build passed (1,583 modules transformed).
- Tests use HTTPX mocked responses and an in-memory SQLite database; no actual WooCommerce customer store was accessed.

## Explicit boundaries

- This connector is read-only. It has no product/order create, update or delete operation, no outbound sync execution, and no provider webhook ingestion.
- Use a WooCommerce API key with **Read** permission, not Write or Read/Write permission.
- Supported entities are products and orders. Customers, coupons, refunds, taxes, shipping, subscriptions, variations beyond provider product payload shape, and other resources have not been separately qualified as supported SyncCore entities.
- Real-store connectivity still requires the operator/user to add the HTTPS store URL and a workspace-specific read-only consumer key/secret, then verify that store.
- Universal destination previews remain staging-only against workspace-supplied schemas that are not yet verified by provider contracts.
- Existing event-to-sync route/planner remains limited to Product v1; WooCommerce is not yet enabled as an automatic event source or destination.
- Other provider integrations (BigCommerce, ERPNext, Salesforce, HubSpot, full Zoho workspace adapter, WMS/SCM/TMS providers) are still incomplete or planned.
- No customer business-system write, Git commit, or push was performed.