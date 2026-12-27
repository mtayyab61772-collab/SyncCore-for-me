# SyncCore Expansion — Phase 1 Foundation

Date: 12 December 2026

## Goal

Start evolving the existing SyncCore application without replacing its
working source provider, destination ERP, partial inventory connector, FastAPI, RabbitMQ, PostgreSQL, or React
components.

This phase establishes the first shared contracts for workspace-owned
connections and provider connector discovery.

## Delivered in this increment

- Added workspace, workspace-membership, and workspace-owned integration
  connection database models.
- Added a connector context contract that carries workspace and connection
  identity into future per-account adapters.
- Added read and write connector Protocols.
- Added a central connector registry.
- Catalog distinguishes implemented, read-only, partial, and planned
  connectors instead of presenting roadmap integrations as working.
- Existing connectors are explicitly marked as not yet multi-account ready.
- Added a backend endpoint: GET /api/v1/connector-catalog.
- Added isolated registry unit tests.

## Workspace model

- Workspace represents one customer organization or agency workspace.
- WorkspaceMember links an identity-provider subject to a workspace and role.
- IntegrationConnection represents one external account connected to one
  workspace. Multiple accounts from the same provider can be represented.
- credential_ref is a secret-manager reference only. OAuth access tokens,
  refresh tokens, API keys, and client secrets must never be stored in
  configuration JSON or returned by APIs.
- configuration_json is for non-secret account settings.
- granted_scopes_json and capabilities_json record approved access and
  connector capabilities.
- Sync is disabled by default on a new connection record.

## Connector contract

A future connector adapter receives ConnectionContext containing:
workspace_id, connection_id, provider, external account ID, non-secret
configuration and a credential reference.

ReadConnector defines connection verification and paginated reads.
WriteConnector adds an explicit idempotent upsert contract. A provider must
only be advertised as write-capable after its adapter, permissions, tests,
idempotency, and audit behavior are implemented.

## Important current limitations

- No end-user authentication or authorization endpoints have been added yet.
- Existing IntegrationAccount, ExternalRecordMapping, IntegrationEvent,
  SyncRun, SyncEvent and source providerWebhookEvent records are still legacy/global
  structures. They must become workspace/connection-scoped before tenant
  APIs are exposed; this increment does not yet provide data isolation.
- The new workspace and connection models are schema foundations only;
  they are not yet exposed as create/update API endpoints.
- Existing source provider, destination provider, and partial inventory connector clients still use their current
  application-level settings. They have not yet been migrated to
  ConnectionContext.
- destination provider public sandbox writes remain disabled.
- The current integration event pipeline is not yet a generic
  cross-provider synchronization engine.
- Database tables can be created in development by the existing
  SQLAlchemy create_all startup path. A formal Alembic migration workflow
  should be introduced before production schema changes.

## Safe next steps

1. Add authentication and workspace membership authorization.
2. Add a secret-manager abstraction and per-connection credential storage.
3. Migrate source provider first to accept ConnectionContext and support multiple
   store accounts.
4. Add account-scoped webhook registration and event routing.
5. Add canonical product, inventory, customer, order, and shipment models.
6. Add destination-side operations only after each provider's API access
   and write permissions are verified.