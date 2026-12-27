# Phase 4.3 — Workspace Connector Management Dashboard

Status: Implemented on 19 December 2026

## Objective

Provide an authenticated workspace UI for managing the workspace-aware source and destination providers connector capabilities delivered in Phases 4.1 and 4.2.

## Dashboard capabilities

- Reuses the externally issued workspace JWT model; it does not issue or refresh access tokens.
- Lists authorized workspaces and their memberships, then loads connections scoped to the selected workspace.
- Registers source provider connections using a validated bare `*.mysource provider.com` domain.
- Registers destination ERP connections against the existing public destination provider sandbox only.
- Provides owner/admin credential management through the dedicated encrypted credential API:
  - source provider: `client_id` and `client_secret`.
  - destination provider: `api_key`.
- Supports credential rotation and revocation, and refreshes the displayed connection state after each operation.
- Provides explicit read-only provider verification.
- Provides bounded provider data reads (25 records per UI request) for source provider products, orders and inventory, and destination provider products, business partners, sales orders and material stock.
- Displays a clear disabled synchronization state and read-only warning.

## Security and safety behavior

- Workspace JWT and provider credential fields are held in component memory only; the UI does not write them to localStorage or sessionStorage.
- Provider credentials are submitted only to the dedicated credential endpoint and cleared from the form after a successful response.
- The UI never renders stored credential values.
- Connection registration, credential changes, verification and revocation are available only to workspace owners/admins.
- Provider data browsing requires a successfully verified connection and uses bounded GET requests.
- No auto-sync controls, write operations, or production business-record mutations were added.

## Verification

- Frontend TypeScript compilation and Vite production build passed on 19 December 2026.
- The build generated the production bundle successfully.
- No live customer provider credentials were used as part of the build.
- Live authenticated browser interaction remains dependent on an externally issued JWT, configured backend database/auth settings and provider credentials.

## Current limitations

- The UI supports only the workspace-aware source and destination providers adapters currently implemented by the backend. partial inventory connector remains outside this milestone.
- destination provider connection setup is pinned to the shared read-only public sandbox; customer destination provider tenant URLs and customer OAuth are not enabled.
- Login, JWT issuance, OAuth authorization-code flows, token refresh and user invitation management are not implemented by this page.
- The data explorer is bounded and does not provide a full pagination workflow in this milestone.
- Synchronization remains disabled; the page is a connection-management and read-only inspection interface, not the Universal Data Synchronization Engine.