# Phase 4.2 — Workspace-Aware Connector Integration

## Scope

Phase 4.2 connects the Phase 4.1 encrypted credential store to the existing source provider and destination ERP read-only connectors. Each request selects one workspace connection, checks the authenticated user's workspace membership, resolves only that connection's opaque credential reference, and constructs an isolated provider client.

No connector receives credentials from another workspace. Secrets are not copied into PostgreSQL configuration JSON, returned by the API, or written to audit events.

## Implemented API

### Verify a connection

`POST /api/v1/workspaces/{workspace_id}/connections/{connection_id}/verify`

- Owner/admin only.
- Resolves the selected connection's workspace-scoped credentials.
- Performs a minimal read-only provider request.
- Updates connection status to `connected` or `connection_failed`.
- Saves granted source provider scopes and a metadata-only audit event.
- Always leaves `sync_enabled=false`.

### Read provider data

`GET /api/v1/workspaces/{workspace_id}/connections/{connection_id}/data/{entity_type}?limit=50`

- Any active workspace member can read a connection after it has been verified.
- The connection must belong to the route's workspace and have status `connected`.
- `limit` is bounded to 1–100 records at the API boundary; the existing destination provider adapter applies its stricter 50-record per-request cap.
- source provider product reads accept an optional cursor. The current orders and inventory methods do not expose cursor paging through this route.
- This route is read-only. It contains no create, update or delete operation.

Supported workspace data reads:

| Provider | Entity types |
|---|---|
| source provider | `products`, `orders`, `inventory` |
| destination ERP | `products`, `business-partners`, `sales-orders`, `material-stock` |

## Credential formats

### source provider

Put the non-secret bare store hostname in the connection's `configuration.shop_domain` field (or use the same bare hostname as `external_account_id`). Example: `example-store.mysource provider.com`.

Store these fields with the Phase 4.1 credentials endpoint:

- `client_id`
- `client_secret`

The connector uses source provider's app client-credentials grant and validates the returned shop identity. The grant is suitable only where the source provider app/store ownership and installation conditions for that grant are met. Authorization-code OAuth and refresh-token handling are not part of this milestone.

### destination ERP

Store one field with the credentials endpoint:

- `api_key`

For safety, the current destination provider adapter remains pinned to the already-approved public destination provider Business Accelerator Hub sandbox at `sandbox.api.destination provider.com/s4hanacloud`. This milestone does not accept arbitrary tenant URLs, destination provider customer-tenant Basic/OAuth credentials or customer-specific communication arrangements. destination provider reads remain read-only.

## Security controls

- The authenticated identity and workspace are checked before resolving credentials.
- The connection ID is queried together with the requested workspace ID.
- Provider clients are created from the selected connection's secrets, not from a process-wide credential singleton.
- source provider domains must be bare `*.mysource provider.com` hostnames; URLs, ports and paths are rejected.
- destination provider requests continue using the pre-approved public sandbox host.
- Connection verification is owner/admin-only.
- Data responses contain provider records, not credentials.
- Application validation errors omit submitted input and validation context so invalid secret values are not echoed.
- CORS now permits the existing credential-management PUT/DELETE methods as well as the new GET/POST methods.
- Synchronization remains disabled and no business-system writes are enabled.

## Explicit limitations

- Workspace-aware integration in this milestone covers source and destination providers only. partial inventory connector is not yet connected to the workspace credential resolver.
- The source provider adapter uses the app client-credentials flow supported by the existing integration. OAuth authorization-code onboarding and automatic refresh workflows are not implemented.
- destination provider is still the shared public read-only sandbox, not a customer-owned destination provider tenant.
- The client instances are constructed per request; connection-pool/token-cache optimization is a later task.
- Real provider verification requires valid customer-provided credentials and configured Phase 4.1 encrypted storage. Automated tests use mocked provider responses and test-only in-memory secrets.
- `sync_enabled` remains false. No bidirectional synchronization is claimed.

## Verification checklist

- [x] Workspace-specific source provider client configuration
- [x] Workspace-specific destination provider API key configuration
- [x] source provider bare-domain validation
- [x] Authenticated verification endpoint
- [x] Bounded read-only data endpoint
- [x] Connection status, scopes and audit metadata
- [x] Secret-free validation error responses
- [x] Connector registry updated to describe workspace readiness for source and destination providers
- [x] Full backend suite passed after implementation (91 passed, 1 skipped).
- [ ] Live provider verification remains pending; no customer credentials were available or used.