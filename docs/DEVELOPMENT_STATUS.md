# NEXAFAB SyncCore — Development Status

Last updated: 27 December 2026

## Product direction

SyncCore is a universal, vendor-neutral business-system integration platform. Its core must not depend on a particular ERP, CRM, commerce, accounting, inventory, warehouse, supply-chain, transport or HR vendor. All external systems communicate with the core through independently implemented connector plugins that implement the shared SDK contracts.

Universal does not mean zero adapter work. A system needs either a compatible generic API profile or a separately qualified connector plugin. No external vendor's API conventions belong in the universal core.

## Current architecture

1. **Universal Core Engine** — workspace isolation, canonical entities, validation, deterministic mapping, routing and sync orchestration.
2. **Universal Connector SDK** — shared read/write/event contracts, connector manifests, capability declarations and trusted plugin registration.
3. **Connector Runtime** — constructs a connector for the exact workspace connection, passing server-resolved credentials and a bounded connection context.
4. **Canonical Data Model** — versioned, vendor-neutral business concepts and entity schemas.
5. **Schema and Mapping Services** — sanitized schema snapshots; explicit, reviewable field mappings and transformations; no AI mapping.
6. **Event and Reliability Services** — normalized envelopes, durable outbox, RabbitMQ, retries, dead-letter recovery and workspace-scoped runs.
7. **Safety and Governance** — payload previews, schema fingerprints, approval records, idempotency, conflict checks, audit and reconciliation.
8. **Destination Execution Contract** — provider-neutral write protocol with fail-closed admission; no live writer is currently qualified.

## Current bundled adapter scope

- Generic REST is the only bundled workspace connector in this build.
- It supports read-only HTTPS JSON APIs using configured entity endpoints and bounded GET requests.
- Authentication profiles include bearer token, API-key header, HTTP Basic and OAuth2 client credentials.
- Hostnames must be explicitly allowlisted by an operator.
- Non-standard API protocols, proprietary payloads, special pagination, signed webhooks and vendor-specific business semantics require an independent SDK plugin.
- No provider-specific connector is bundled or advertised as a working integration in this build.
- External plugin packages are not automatically discovered yet; trusted plugin registration/loading must be supplied by application code.

## Implemented platform foundations

- FastAPI backend and React/TypeScript dashboard.
- PostgreSQL models and Alembic migration foundation.
- Workspace identity, membership authorization and workspace-owned connection records.
- Encrypted connector credential references; production KMS or secret-manager integration remains a deployment requirement.
- Universal Connector SDK contracts, manifest validation, trusted plugin registry and conformance-test foundation.
- Versioned canonical entity catalog and deterministic semantic mapping engine.
- Sanitized schema discovery and workspace-scoped mapping approvals.
- Universal destination payload previews, schema-bound approval and safety history.
- Workspace sync planning, event routing, durable transactional outbox, RabbitMQ retry/DLQ and recovery workflows.
- Provider-neutral destination write contract, authorization records, attempt ledger and fail-closed writer resolution.
- No destination writer is currently admitted for live customer execution.

## Architecture boundaries

- Shared core services consume SDK interfaces and canonical contracts, never concrete vendor clients.
- Connector manifests declare supported entities and capabilities. The core does not infer one application's data model from another application's field names or record IDs.
- Workspace isolation and credential ownership are enforced before a connector is constructed.
- A connector's read capability never grants write capability.
- Connector-specific authentication, HTTP/API versions, payload formats, pagination, rate limits, webhooks and error semantics stay inside its plugin.
- All field mapping remains deterministic, explicit, versioned and approval-controlled.

## Next engineering priorities

1. Complete a trusted external plugin registration/loading mechanism for independently packaged connectors.
2. Expand configuration-driven generic protocols only where their security and API semantics are genuinely reusable.
3. Extend canonical entities, schema versioning, mapping and identity rules to more business domains.
4. Complete provider-neutral destination writer qualification without weakening the default fail-closed policy.
5. Add conformance and end-to-end tests for each separately installed connector.
6. Complete production deployment hardening: managed secrets, migration review, queue monitoring, backups/restore, egress controls, rate limits, alerts and incident/recovery procedures.

## Verification policy

A change is complete only after its implementation, focused tests, full backend regression, applicable frontend build, clean Git working tree and Git checkpoint have been verified. A local unit-test pass does not prove production readiness. No live provider mutation is claimed unless the remote system confirms it and the result is read back and reconciled.