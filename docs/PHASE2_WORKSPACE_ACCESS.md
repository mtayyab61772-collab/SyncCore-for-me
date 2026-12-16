[Reading 54 lines from start (total: 54 lines, 0 remaining)]

# SyncCore Phase 2 — Workspace Access and Connection Management

## Delivered in this increment

- Added fail-closed HS256 JWT verification for tokens issued by a trusted external identity provider.
- Added issuer, audience, expiry, not-before, subject, algorithm, and signature validation.
- Added authenticated workspace creation and membership-scoped workspace listing.
- The workspace creator becomes the active owner.
- Added workspace-scoped integration connection creation and listing.
- Only workspace owners and admins can register connections.
- Connection creation only accepts providers with a non-planned connector implementation.
- Connection configuration rejects secret-like keys recursively, including snake_case, camelCase, kebab-case, and authorization-header variants; credentials are never accepted by these endpoints.
- Workspace names and external account IDs are trimmed and reject blank values.
- New connections remain pending with synchronization disabled.
- Existing legacy integration routes are unchanged and are not yet tenant-scoped.

## Required identity-provider contract

The identity provider must issue compact JWTs signed with HS256 and these claims:

- iss: exact configured AUTH_JWT_ISSUER
- aud: configured AUTH_JWT_AUDIENCE (string or array)
- sub: stable user identifier
- exp: token expiry timestamp
- Optional nbf: token activation timestamp

SyncCore verifies tokens but does not issue tokens, collect passwords, or implement social login. Use a trusted identity provider and keep the shared signing secret server-side.

Configure in the local secret file:

- AUTH_JWT_SECRET: random secret with at least 32 UTF-8 characters
- AUTH_JWT_ISSUER: exact issuer URL/identifier
- AUTH_JWT_AUDIENCE: API audience identifier

If these values are absent or invalid, workspace APIs fail closed with HTTP 503. Do not use a sample secret in production.

## API

- POST /api/v1/workspaces
- GET /api/v1/workspaces
- POST /api/v1/workspaces/{workspace_id}/connections
- GET /api/v1/workspaces/{workspace_id}/connections

Connection requests accept only non-secret account metadata. credential_ref remains unset until a server-side secret manager integration is implemented. Provider connectors still use their existing application-level settings; registering a connection does not yet make that provider multi-account capable or start synchronization.

## Remaining before production tenant rollout

1. Integrate a managed OIDC identity provider and its key rotation process (prefer asymmetric JWKS validation for production).
2. Add server-side secret-manager resolution and OAuth connection flows.
3. Add Alembic migrations and apply them to managed PostgreSQL.
4. Scope legacy sync runs, mappings, webhook events, and integration events by workspace and connection.
5. Migrate connector clients to consume ConnectionContext.
6. Add connection verification, credential rotation, disconnect and deletion workflows.
7. Add integration/API tests against PostgreSQL and the chosen identity provider.
