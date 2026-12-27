# Phase 5.12 — Workspace-aware universal event orchestration

## Delivered

- Added tenant and connection metadata to `integration_events`: workspace ID, connection ID, provider, entity type, external record ID, source version, schema version, idempotency key, trace ID and occurred-at timestamp.
- Added workspace/connection/provider/entity/idempotency metadata to `integration_event_outbox`.
- Added additive Alembic revision `20261221_0012`. New fields are nullable to preserve historical global event records. PostgreSQL receives explicit `SET NULL` foreign keys; SQLite keeps the metadata-created foreign keys from its bootstrap schema.
- Reused the provider-neutral `ConnectorEventEnvelope` contract for event validation and stable workspace/connection-scoped idempotency keys.
- Added authenticated `POST /api/v1/workspaces/{workspace_id}/connections/{connection_id}/events`. It checks active workspace membership, exact workspace ownership of the connection, verified connection status, entity/event type consistency, JSON payload size, normalized provider identity and event-envelope validity.
- The API commits the IntegrationEvent and outbox row in one transaction. Repeated deliveries with the same idempotency identity return the existing event. Reusing an event identity with changed content returns HTTP 409.
- Added a generic durable `record.events` route, with its retry and dead-letter queues, for CRM/accounting/WMS/other normalized entity types not represented by the product/inventory/order/fulfillment queues.
- Event publisher headers carry safe routing metadata; the message body retains the full normalized envelope and the stable internal event key.
- The worker validates generic entity/event consistency, records the event pipeline outcome and acknowledges the message. It does not claim that a destination business record has been written.
- Added authenticated workspace-scoped event metadata history at `GET /api/v1/workspaces/{workspace_id}/events`.
- Added workspace-scoped operator recovery at `POST /api/v1/workspaces/{workspace_id}/events/{event_id}/retry`. Recovery requires the event to belong to that workspace, to be dead-lettered or failed to publish, and for its original source connection to remain verified.
- Added tests for provider-neutral routing, workspace ownership/isolation, duplicate event idempotency, payload conflicts, verified connection gating, workspace history and safe recovery.

## Important boundaries

- The workspace event endpoint is an authenticated normalized-event API for trusted connector adapters and workspace users. It is not a public webhook endpoint and does not replace provider-specific webhook signature verification.
- Generic `record.events` routing makes event transport provider-neutral; it does not implement every provider webhook, polling API, CRM/ERP transformer or destination write.
- The current worker validates, routes and records the event pipeline. Universal mapping/execution still needs to consume the canonical payload, select approved deterministic mapping rules, create guarded sync operations and invoke an authorized destination adapter.
- Delivery is at-least-once. A crash after broker confirmation but before the outbox row is marked published may republish a message. Terminal-status checks suppress later duplicate deliveries, but concurrent in-flight consumer claims and provider-side idempotency remain required before side-effecting handlers are enabled.
- source provider product events remain safely held while the available destination provider sandbox is read-only. No real business-system writes were performed in this milestone.

## Verification

- Focused event/workspace/migration test suite: see Phase 5.12 verification in `docs/DEVELOPMENT_STATUS.md`.
- Deployment is complete only after migration `20261221_0012` is applied, API/worker are rebuilt, and a live authenticated workspace event is observed in PostgreSQL, RabbitMQ and the workspace-scoped event history.