# Phase 5.20 — Salesforce workspace read-only CRM connector

## Implemented

- Added a workspace-isolated Salesforce REST API adapter using a fixed API version v66.0 and the configured Salesforce instance URL.
- Added Salesforce as a read_only / multi_account_ready connector in both connector SDK and provider catalog.
- Supports only canonical contact and company, mapped to Salesforce Contact and Account sObjects.
- Generates SOQL only from static per-entity field lists. The caller cannot submit SOQL, sObject names, field lists, URL paths, or hostnames.
- Uses a pre-issued OAuth access token held by the workspace credential store and sends it only as a Bearer Authorization header.
- Connection verification makes an authenticated GET against the fixed REST API version root.
- Data reads use GET-only query endpoints. Results page through Salesforce nextRecordsUrl; the adapter validates the exact same-version query-locator path and always resolves it against the configured Salesforce instance origin.
- Schema discovery uses the sObject describe resource, filters metadata through the field allowlist, returns field types/labels/required flags, and persists no customer record values.
- URL security requires HTTPS, a *.salesforce.com hostname, and no URL credentials, path prefix, query, fragment or non-default port. The account ID must match the configured host.
- Security additionally includes DNS public-address checks, redirects disabled, proxy environment disabled, bounded timeout, 5 MiB streamed response maximum, strict continuation-path parsing and workspace/connection/account context binding.
- Added dashboard configuration for the Salesforce instance URL and pre-issued OAuth access token; contact and company data explorer and schema-discovery controls are enabled.
- Added tests for URL/account validation, token handling, fixed query fields, nextRecordsUrl security, Contact/Account reads, describe schema filtering, provider admission, API lifecycle and workspace-isolated credential resolution.

## Verification on 24 December 2026

- Focused Salesforce tests: 15 passed.
- Full backend test suite: 260 passed, 1 skipped.
- Python compileall passed.
- Frontend TypeScript/Vite production build passed (1,584 modules; JS bundle 353.08 kB).
- Tests use mocked provider responses and in-memory SQLite; no actual Salesforce org or CRM records were accessed.

## Explicit boundaries

- Read-only only. No Salesforce insert/update/upsert/delete, Bulk API, Composite writes, CDC, Platform Events, webhooks, scheduled polling or automatic sync is enabled.
- Only Contact and Account objects are supported. Opportunities/Deals, Leads, Cases, custom objects and other Salesforce resources are not implemented.
- OAuth token issuance and refresh-token rotation are not implemented. A workspace admin must provide a pre-issued access token and a valid instance URL. Access tokens are short-lived and must be replaced through the credential update flow when expired.
- The user's Salesforce Connected App, OAuth scopes, org permissions, network policy and API entitlement must be qualified against the actual org before real use.
- Provider event routing remains Product v1-only; no Salesforce source/target event route is activated.
- Universal destination preview remains staging-only; no cross-provider business-record write is authorized.


## Phase 5.20 live deployment verification — 24 December 2026

- Docker API and worker images rebuilt with the Salesforce connector; API and worker containers recreated successfully.
- Live API health endpoint returned healthy.
- Dashboard at http://127.0.0.1:5173/ returned HTTP 200.
- PostgreSQL remained at Alembic head 20261224_0014; no migration was needed for Phase 5.20.
- Live OpenAPI exposed the workspace data-read and schema-discovery routes.
- API, worker, PostgreSQL, RabbitMQ and Redis were running; RabbitMQ health check passed.
- git diff --check passed; Git only emitted standard Windows LF-to-CRLF notices.
- No actual Salesforce org was connected; no CRM records were changed.