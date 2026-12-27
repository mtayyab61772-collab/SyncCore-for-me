# NEXAFAB SyncCore

**Universal, vendor-neutral business software integration platform.**

SyncCore is designed to let different business applications exchange business data through one shared integration engine. Its core is independent of any ERP, CRM, accounting, e-commerce, inventory, warehouse, supply-chain, transport or other software vendor.

Universal does not mean every application connects automatically without an adapter. Each external system must expose a compatible API or have a separately implemented connector plugin. The architectural rule is that the core never contains vendor-specific API logic.

## Target architecture

```text
BUSINESS APPLICATIONS
ERP · CRM · Finance · Commerce · WMS · SCM · TMS · HR · Other
                         |
              Installed connector plugins
        REST · GraphQL · SOAP · OData · Webhooks · Polling
                         |
           Universal Connector Runtime / SDK
 Trusted manifests · workspace binding · credentials · capabilities
                         |
               UNIVERSAL SYNCCORE CORE
 Canonical entities · schema discovery · deterministic mapping
      validation · routing · sync planning · orchestration
                         |
             EVENT AND RELIABILITY SERVICES
  Normalized event envelope · PostgreSQL · RabbitMQ · outbox
          retry · dead-letter recovery · replay
                         |
              SAFETY AND GOVERNANCE SERVICES
 previews · approvals · idempotency · conflict checks · audit
              reconciliation · execution policy
                         |
              Any qualified destination connector
```

The core exchanges canonical data contracts with connector plugins. A plugin translates between one external API's data model and those shared contracts. It cannot bypass workspace isolation, mapping approvals, execution authorization or universal safety rules.

## Universal core components

| Component | Responsibility |
|---|---|
| Workspace and identity layer | Tenant boundaries, membership, authorization and per-connection credential references |
| Connector SDK and registry | Shared contracts, manifests, trusted plugin registration and conformance requirements |
| Canonical data model | Vendor-neutral business entities and versioned field concepts |
| Deterministic mapping engine | Explicit field mappings and transformations; pending rules require approval; no AI mapping |
| Schema discovery | Inspect configured endpoints and save sanitized field metadata, not business-record values |
| Sync planner and orchestrator | Compare source and target samples, validate identities and create reviewable sync plans |
| Event engine | Normalized event envelopes, durable outbox, RabbitMQ, retry, dead-letter queue and recovery |
| Safety and governance | Snapshot fingerprints, previews, approval workflow, idempotency, conflicts and audit history |
| Execution contract | Provider-neutral destination-write contract; writers remain disabled until independently qualified |

## Current bundled connector scope

**Generic REST is the only bundled workspace connector in this build.** It is a reusable read-only adapter for APIs that expose JSON collections over HTTPS. The operator must allowlist exact public API hostnames.

It supports workspace-scoped bearer-token authentication, API-key headers, HTTP Basic authentication, OAuth2 client-credentials tokens obtained from a relative path on the approved API host, configurable entity-to-relative-endpoint maps, bounded GET requests, offset pagination and sanitized schema discovery.

Generic REST does not automatically support proprietary pagination, custom payload formats, signed webhooks, arbitrary GraphQL or SOAP operations, or a product's special business rules. Those require a dedicated plugin.

The Universal Connector SDK and plugin registry remain in the project. They define how future independent connectors declare their supported entities, authentication methods and capabilities. In this build no additional vendor-specific plugins are bundled or automatically discovered. A trusted application-level registration/loading mechanism is still required before an external plugin can be used.

## Connector extension model

A future connector plugin implements the shared SDK contracts and declares a manifest with a unique provider key, display name, category, version, supported canonical entities, authentication methods and capabilities such as read, schema discovery, webhook ingestion, polling or write.

Connector code handles its own external API details. Shared SyncCore services must not import that connector's HTTP client or branch on its vendor name.

## Security and execution boundaries

- Credentials are resolved server-side and stored through the configured secret store. They are not stored in connection configuration JSON or exposed in API responses.
- Generic REST requires exact operator-approved HTTPS hostnames, blocks redirects, disables environment proxy inheritance, rejects non-public DNS resolutions and limits response size.
- Schema snapshots store field names, observed types, hashes and sample counts—not sampled business values.
- Mapping is deterministic and explicit. No fuzzy or AI-based mapping is performed.
- Read capability does not imply write capability.
- Destination writes stay fail-closed until a plugin proves tenant binding, provider schema, idempotency, atomic concurrency, read-back reconciliation and operational reliability.
- Unknown write outcomes must be reconciled before retry; they are never blindly replayed.

## Development and verification

### Start the local stack

From the repository root:

    .\START_SYNCCORE.bat

Current Windows development ports:
- Dashboard: http://127.0.0.1:5174
- API health: http://127.0.0.1:8001/health
- API docs: http://127.0.0.1:8001/docs
- RabbitMQ management: http://127.0.0.1:15672

### Backend tests

    Set-Location backend
    .\.venv\Scripts\python.exe -m pytest tests -q

### Frontend production build

    Set-Location frontend
    npm ci
    npm run build

### Database migrations

After configuring DATABASE_URL and backing up the intended database:

    Set-Location backend
    .\.venv\Scripts\python.exe -m alembic upgrade head
    .\.venv\Scripts\python.exe -m alembic current

Do not use ORM create_all to modify production schemas. Apply reviewed migrations as a deployment step.

## Production readiness

A successful local test suite does not prove production readiness. A customer deployment still requires reviewed PostgreSQL migrations, a managed KMS or secret manager, queue monitoring, backup and restore drills, outbound network controls, operational alerts, rate-limit handling, connector contract tests and end-to-end verification between independent authorized systems.

**Product principle:** add connectors at the SDK boundary; keep the SyncCore core universal.