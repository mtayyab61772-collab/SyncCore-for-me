# Phase 5.19 — HubSpot workspace read-only CRM connector

## Implemented

- Added a HubSpot CRM Objects API workspace adapter, registered in the connector SDK and default provider catalog as `read_only` and `multi_account_ready`.
- Uses HubSpot's dated `2026-09` CRM Objects API endpoints at the fixed `https://api.hubapi.com` origin and a workspace-specific private-app/service-key token using the Bearer authorization header.
- Requires a numeric HubSpot portal ID as the workspace connection's external account identifier. This ID is a user-supplied account label used for connection separation and display; the adapter does not independently validate that it matches the token's portal.
- Supports only canonical `contact` and `company` entities, with explicit property allowlists. Deals are intentionally excluded because the current canonical entity catalog has no corresponding CRM-deal entity.
- Verification performs bounded read requests for both contacts and companies, checking that the configured token can read both object types.
- Data reads are GET-only, page size is capped at 100, and paging uses HubSpot's `paging.next.after` cursor.
- Security boundaries include a fixed API host (no user-configurable URLs), fail-closed DNS checks for non-public addresses, redirects disabled, proxy-environment trust disabled, bounded timeout, streamed 5 MiB response cap, bounded cursor validation, and workspace/connection/portal context binding.
- Source schema discovery inspects up to ten records in memory and returns field structure only; it does not retain contact names, email addresses, or other sample values.
- Added HubSpot workspace registration and private-app-token credential entry to the dashboard, read explorer entity options, and schema-discovery action.
- Added adapter tests, connector-catalog tests, provider-admission tests, and API lifecycle tests for connection verification, read access, and schema snapshot sanitization.

## Verification on 24 December 2026

- Focused HubSpot suite: **14 passed** across adapter, registry, workspace admission and API lifecycle tests.
- Full backend suite after Phase 5.19: **245 passed, 1 skipped**.
- Python compileall passed.
- Frontend TypeScript/Vite production build passed (1,584 modules; JS bundle 349.84 kB).
- Tests use mocked HTTP responses and in-memory SQLite; no actual HubSpot account or CRM records were accessed.

## Explicit boundaries

- Read-only only: no contact/company create, update, merge, association changes, deletes, webhook ingestion or automatic sync.
- Deals, tickets, custom objects, marketing events, activity objects, and other HubSpot resources are not included.
- A private app/service key requires read scopes for both `crm.objects.contacts.read` and `crm.objects.companies.read`. Verification exercises both endpoints; a missing scope should fail the connection verification.
- The portal ID is entered by the workspace admin and is not verified against the token's actual portal identity in this phase.
- HubSpot is not yet enabled as an event-to-sync source/destination; the existing route planner remains Product v1-only.
- Universal destination payload previews remain non-executable staging against workspace-supplied, unverified target schemas.


## Final runtime deployment verification — 24 December 2026

- Docker API and worker images were rebuilt with the HubSpot connector. API and worker containers were recreated successfully.
- API health endpoint returned `healthy`.
- Dashboard at `http://127.0.0.1:5173/` returned HTTP 200.
- Alembic current revision: `20261224_0014 (head)`.
- Live OpenAPI exposed the authenticated workspace schema-discovery route.
- API, worker, PostgreSQL, RabbitMQ and Redis were running; RabbitMQ health check passed.
- `git diff --check` passed.
- No actual HubSpot tenant was connected and no customer CRM data was changed.