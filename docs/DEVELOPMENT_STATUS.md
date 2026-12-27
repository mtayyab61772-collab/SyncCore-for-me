# NEXAFAB SyncCore — Development Status

Last updated: 27 December 2026

## Product direction

SyncCore is a universal, vendor-neutral business-system integration platform. The core must not depend on a particular ERP, CRM, commerce, warehouse, accounting, supply-chain or transport vendor. External systems are isolated behind adapters implementing the shared connector contracts.

## Architecture

1. **Universal Core Engine** — workspace isolation, canonical entities, validation, mapping, routing and synchronization orchestration.
2. **Universal Connector SDK** — shared read/write contracts, connector manifests, conformance checks and trusted adapter registration.
3. **Connector Registry** — discovers available adapters and their verified capabilities without embedding vendor logic in the core.
4. **Canonical Data Model** — stable entity concepts and field paths independent of any external data model.
5. **Deterministic Mapping Engine** — explicit, versioned, reviewable mapping and transform rules; no AI-based field mapping.
6. **Event and Sync Orchestration** — normalized event envelopes, durable outbox, RabbitMQ delivery, retries, dead-letter recovery and workspace-scoped runs.
7. **Safety and Execution Controls** — previews, schema fingerprints, approvals, idempotency, optimistic-concurrency contracts, audit history and fail-closed writer admission.

## Current implementation baseline

- FastAPI backend and React/TypeScript dashboard.
- PostgreSQL data model and Alembic migration foundation.
- Workspace identity, membership checks and workspace-scoped connection records.
- Encrypted connector credential references; production KMS/secret-manager integration remains a deployment requirement.
- Universal connector SDK, trusted plugin registry and connector conformance harness.
- Deterministic semantic mapping engine with canonical entity validation and approval controls.
- Universal destination payload previews, schema-bound approval and safety history.
- Workspace-aware sync planning, event routing, durable event outbox, RabbitMQ retry/DLQ and recovery workflows.
- Read-only workspace adapters currently include Generic REST, WooCommerce, ERPNext, HubSpot and Salesforce. A separate Zoho Inventory client remains partial and is not fully workspace-integrated.
- Destination execution foundations include approval records, attempt ledgers, idempotency and a provider-neutral write contract. No live destination writer is currently admitted for customer execution.

## Explicit architecture boundaries

- Vendor-specific API formats, credentials, pagination, webhooks and rate limits belong inside individual adapters.
- Shared services must consume the connector SDK and canonical contracts, not import vendor clients.
- Provider support is capability-based: a connector is not advertised as production-ready merely because a client class exists.
- Read capability does not imply write capability.
- Writes remain fail-closed until schema, tenant binding, idempotency, concurrency, security, read-back and operational qualification are independently verified.
- Mapping is deterministic and explicit. There is no AI mapping engine.
- No provider-specific adapter is allowed to become a dependency of the universal core.

## Next engineering priorities

1. Keep removing legacy provider-coupled flows and consolidate callers on universal planning, mapping, destination-preview and safety APIs.
2. Complete the provider-neutral writer admission and execution lifecycle without enabling unqualified live writes.
3. Strengthen connector SDK conformance, workspace credential isolation and provider contract-test tooling.
4. Complete production deployment hardening: managed secrets, database migration review, queue monitoring, backups/restore, egress controls, rate limits, alerting and end-to-end tests.
5. Add external-system adapters only as independent plugins after their contracts and test environments are verified.

## Verification policy

A feature is considered complete only after its implementation, focused tests, full regression tests, applicable frontend build and Git checkpoint have been verified. A local test pass does not prove production readiness. No live provider mutation is reported unless the remote system confirms it and the result is read back and reconciled.
