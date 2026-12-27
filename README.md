# NEXAFAB SyncCore

**Vendor-neutral business systems integration middleware.**

NEXAFAB SyncCore is designed to connect different business applications through provider adapters and a shared data-exchange engine. The target scope includes CRM, ERP, ecommerce, accounting, inventory, warehouse, supply-chain and transport systems. Different companies can use different vendors; SyncCore provides a consistent integration layer between supported systems.

SyncCore is being developed as a universal integration platform. Its core engine, canonical data model, mapping, routing, event processing, synchronization and safety controls must remain independent of any individual vendor. External systems are connected only through isolated adapters that implement the shared connector contract; no single vendor defines the product architecture.

## Architecture

    CRM / ERP / Ecommerce / Accounting / WMS / SCM / TMS / Other systems
                                  |
                     Provider-specific adapters
            REST / GraphQL / OData / SOAP / webhooks / polling
                                  |
             Workspace authentication and secret management
                                  |
               Schema discovery and canonical data contracts
                                  |
                 Deterministic semantic mapping and rules
                                  |
               Validation, routing and sync orchestration
                                  |
              RabbitMQ event processing / retries / DLQ
                                  |
            Conflict checks, idempotency and execution approvals
                                  |
               Destination adapters and read-back checks
                                  |
                 Audit, monitoring and reconciliation

The central engine should remain provider-independent. Adapter code handles vendor-specific API details; shared services handle workspace isolation, data contracts, mapping, validation, routing, safety and observability.

## Current implementation status

| Area | Current status |
|---|---|
| FastAPI backend and React/TypeScript dashboard | Implemented |
| PostgreSQL models and Alembic migration foundation | Implemented; production DB migration still requires deployment validation |
| RabbitMQ worker and event pipeline | Durable transactional outbox, confirmed publishing, workspace-aware normalized envelopes, generic record routing, retry/DLQ and tenant-scoped recovery; at-least-once delivery semantics; side-effecting consumer idempotency remains |
| Redis service | Configured in local Compose stack |
| Workspace identity and membership authorization | Implemented |
| Workspace-specific encrypted connector credential references | Implemented; production KMS/secret manager integration remains a deployment requirement |
| Schema discovery and deterministic mapping approvals | Implemented foundation; Generic REST workspace discovery persists sanitized connection-linked schema snapshots |
| Workspace sync planning, payload preview, idempotency and conflict checks | Implemented foundation |
| Execution approvals, attempt records and provider-neutral write contract | Implemented foundation; strict workspace/entity-bound writer resolution added; no provider/entity write is admitted |
| Universal Connector SDK and event envelope | Shared workspace-aware contracts, trusted plugin registry, normalized event envelope and RabbitMQ routing |
| Generic REST connector | Workspace-scoped, read-only adapter; requires exact operator-approved HTTPS hostnames |
| WooCommerce, ERPNext, HubSpot, Salesforce | Workspace-scoped read-only adapters |
| Zoho Inventory | Partial client; not fully workspace-integrated |
| BigCommerce | Planned; no active workspace adapter |
| Provider-neutral conformance harness | Phase 5.36 sandbox connector and reusable read-adapter qualification suite implemented |

Do not interpret a provider listed in the catalog as connectable until its implementation status, operator configuration, credentials, supported entities and operations have been verified. Workspace adapters share the same connector contract and registry. Generic REST additionally requires an exact operator hostname allowlist. See [docs/UNIVERSAL_CONNECTOR_SDK.md](docs/UNIVERSAL_CONNECTOR_SDK.md) for the adapter contract and extension model.

## Safety boundaries

- Workspace connection records are isolated by workspace and account.
- Provider credentials are stored via the configured secret-store backend; they must not be committed or placed in connection configuration JSON.
- Schema discovery and mapping previews are read-only.
- Mapping rules must be deterministic, explicit and approved by an authorized workspace owner/admin.
- A provider read capability does not imply write capability.
- Provider/entity destination writes remain disabled unless adapter availability, provider schema, tenant qualification, atomic concurrency protection and explicit execution enablement are all independently verified.
- The Phase 5.36 sandbox connector is test-only, performs no network requests and is not registered as a customer-facing provider.
- Unknown write outcomes must be reconciled before any retry. They must never be blindly replayed.

## Local development

### Requirements

- Windows 10/11 or Linux/macOS development environment
- Docker Desktop with WSL 2 on Windows
- Python environment in backend/.venv
- Node.js and npm for the frontend

### Start the stack

From the repository root:

    .\START_SYNCCORE.bat

The current Windows launcher uses the local ports below:

- Dashboard: http://127.0.0.1:5174
- API health: http://127.0.0.1:8001/health
- API documentation: http://127.0.0.1:8001/docs
- RabbitMQ management: http://127.0.0.1:15672

Keep Docker Desktop, the backend containers and the Vite frontend process running while using the dashboard. The API may be healthy while an external provider is disconnected; check provider status separately.

### Backend tests

Run from the backend directory so the app package resolves correctly:

    Set-Location backend
    .\.venv\Scripts\python.exe -m pytest tests -q

### Frontend production build

Run from the frontend directory:

    Set-Location frontend
    npm ci
    npm run build

### Database migrations

From the backend directory, after DATABASE_URL points to the intended database and a backup has been taken:

    .\.venv\Scripts\python.exe -m alembic upgrade head
    .\.venv\Scripts\python.exe -m alembic current

For production, apply reviewed migrations as a deployment step. The Alembic environment uses `DATABASE_URL` when present; otherwise it falls back to the development URL in `alembic.ini`. Do not rely on ORM create_all to alter existing tables. Disable automatic table creation in production.

## Local secrets

The Windows launcher reads the private environment file at:

    %USERPROFILE%\.nexafab-synccore\.env

Use .env.example as the template. Configure the secret-store backend and encryption key before using workspace credential endpoints. Never commit .env, provider keys, client secrets, API tokens or private certificates.

For production, protect the encrypted secret directory using operating-system ACLs and use a managed KMS/secret manager with key rotation and backup procedures.

## Key API groups

- /health - API health only; does not prove external provider connectivity.
- /api/v1/connector-catalog - provider catalog and declared capability status.
- /api/v1/workspaces - workspace and membership operations.
- /api/v1/workspaces/{workspace_id}/connections - workspace-owned provider connections.
- /api/v1/semantic-mapping - schema discovery, mapping rules and approvals.
- /api/v1/sync - sync planning, previews and run history.
- /api/v1/events - global development event queue, worker status and transactional outbox status.
- /api/v1/workspaces/{workspace_id}/connections/{connection_id}/events - authenticated normalized workspace event ingestion.
- /api/v1/workspaces/{workspace_id}/events - workspace-scoped event metadata history and retry controls.
- /api/v1/sync/authorizations and execution routes - guarded execution workflow.
- /api/v1/write-readiness - provider/entity read and write-admission status.

See docs/DEVELOPMENT_STATUS.md for detailed milestone history and docs/UNIVERSAL_CONNECTOR_SDK.md for the connector extension model.

## What “complete” means for a customer deployment

A reusable middleware codebase is not production-ready merely because its dashboard loads or unit tests pass. Before a customer launch, SyncCore still needs a deployment-specific security review, production database migration, managed secret storage, monitored queue infrastructure, backups and restore drills, network egress controls, provider contract tests, rate-limit handling, operational alerting and end-to-end tests between at least two authorized provider accounts. Each provider's real API scopes and data mappings must also be verified with that customer.

NEXAFAB SyncCore is an evolving platform. Provider capabilities are only enabled after implementation and verification.
## Generic REST connector (read-only)

The Generic REST adapter is a reusable bridge for APIs that expose JSON record collections. It is not an unrestricted URL proxy and it does not make an API compatible if that API uses custom authentication, proprietary pagination or a non-JSON contract.

### Operator host approval

Before a workspace can register a Generic REST connection, the operator must set an exact DNS hostname allowlist in the private backend environment file:

    SYNCCORE_GENERIC_REST_ALLOWED_HOSTS=api.example.com,services.example.org

Use DNS hostnames only. Do not include a scheme, ports, paths or wildcards. Keep this setting empty to disable Generic REST. Restart/rebuild the backend after changing it. Do not allow internal, private or metadata service hostnames. Production deployments must also enforce outbound network restrictions at the firewall/container/network layer; application DNS checks do not replace an egress firewall.

### Workspace connection configuration

The dashboard supports an HTTPS API origin, an entity-to-relative-path JSON object, response-array field name and one authentication profile:

- Bearer token: encrypted credential key token.
- API key header: encrypted credential key api_key, with a configurable non-reserved header name.
- HTTP Basic: encrypted credential keys username and password.

Example entity configuration:

    {
      "base_url": "https://api.example.com",
      "entities": {
        "contacts": "/v1/contacts",
        "companies": "/v1/companies"
      },
      "response_key": "data",
      "auth_type": "bearer"
    }

The API host must match the operator allowlist and external_account_id. Entity paths must be relative paths with no host, query, fragment, traversal or encoded path segments.

### Runtime contract and limits

- Read-only HTTPS GET requests only. No create/update/delete actions.
- Pagination uses limit and offset; maximum 100 records per page.
- A JSON response may be a root array or an object containing the configured response-array key.
- Each response record must be a JSON object. An optional boolean has_more controls paging; otherwise a full page indicates another page may exist.
- Redirects are blocked. Environment proxy variables are not trusted (trust_env=false).
- DNS is checked for globally routable addresses before requests, and private/non-public resolutions are rejected.
- Each response is streamed with a hard 5 MiB size limit.
- Schema discovery samples at most 10 records and persists field paths/types/hash/sample count only. Record values and credentials are not saved in the schema snapshot.
- Generic REST is not a provider-specific OAuth client. Providers requiring OAuth refresh, signed requests, nonstandard pagination, webhook signatures or custom envelopes need a dedicated adapter.

A connection remains read-only and sync_enabled=false. The Generic REST connector must not be enabled for write execution merely because the source endpoint supports GET.
