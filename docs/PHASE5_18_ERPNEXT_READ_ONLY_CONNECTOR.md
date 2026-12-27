# Phase 5.18 — ERPNext / Frappe workspace read-only connector

## Implemented

- Added an ERPNext/Frappe REST API v1 workspace adapter implementing the shared read connector and schema discovery protocols.
- Replaced ERPNext's planned connector catalog entry with read_only status, a workspace-connection account mode, and multi-account admission.
- The adapter is restricted to explicit DocType mappings and selected field lists. It does not accept arbitrary DocTypes, arbitrary resource paths, or arbitrary Frappe whitelisted methods.
- Supported SyncCore entity keys: product (Item), contact (Contact), company (Company), customer (Customer), supplier (Supplier), address (Address), location/warehouse (Warehouse), inventory_balance (Bin), sales_order (Sales Order), purchase_order (Purchase Order), shipment (Delivery Note), invoice (Sales Invoice), payment (Payment Entry), and employee (Employee).
- Sales/purchase/shipment/invoice parent resources include their configured `items` child-table fields where supported by the ERPNext role's permissions; child DocTypes are not exposed as separate collection endpoints.
- Uses workspace-scoped encrypted `api_key` and `api_secret` credentials resolved through the existing credential service and Frappe's `Authorization: token api_key:api_secret` header.
- Verification uses only the fixed read-only identity method `frappe.auth.get_logged_user`.
- Data reads use only GET on `/api/resource/{allowlisted DocType}`, with fields constrained by the adapter and page offsets via `limit_start` / `limit_page_length` (page size capped at 100).
- Added HTTPS-only site URL validation, hostname/account binding, public DNS fail-closed checks, redirects disabled, environment proxy trust disabled, 3–30 second timeout, and a streamed 5 MiB response cap.
- Added schema discovery for at most ten records per entity. Persisted metadata contains field paths/types and hashes, never source sample values.
- Added ERPNext configuration and credential inputs, data explorer entities and schema-discovery action to the workspace dashboard.
- Added tests for credential isolation, authentication, registration, URL policy, DocType allowlisting, pagination, response safety, schema sanitization, and API lifecycle.

## Verification

- Focused ERPNext group: **18 passed**.
- Full backend suite after Phase 5.18: **229 passed, 1 skipped**.
- Python compileall passed.
- Frontend TypeScript/Vite production build passed (1,583 modules; JS bundle 338.17 kB).
- Docker API and worker images rebuilt and restarted successfully. Live API `/health` returned `healthy`; dashboard `http://127.0.0.1:5173/` returned HTTP 200.
- PostgreSQL, RabbitMQ, Redis, API and worker containers were all running after deployment; RabbitMQ health check passed.
- Active PostgreSQL migration head remains `20261224_0014`; Phase 5.18 required no schema migration.
- `git diff --check` passed (Git reported only standard Windows line-ending conversion notices).
- Tests use mocked HTTP responses and an in-memory SQLite database. No actual ERPNext site or business records were accessed.

## Explicit boundaries

- ERPNext integration is read-only. No create, update, submit, cancel, delete, file upload, arbitrary RPC, webhook ingestion, or automatic event sync is implemented.
- Only the listed DocTypes and fields are exposed. Real customer site permissions and any custom DocTypes/fields must be checked against the specific site.
- Actual site connectivity requires an administrator to register an HTTPS base URL and supply a dedicated integration user's API key/secret. The Frappe user should be assigned the minimum necessary read roles/permissions.
- Schema discovery is sample-based and stores structure only. It is not complete DocType metadata discovery.
- Universal destination previews remain non-executable staging contracts. Product v1 event routing does not automatically activate ERPNext.
- Other unfinished integrations include BigCommerce, Salesforce, HubSpot, full Zoho, WMS, SCM and TMS providers.