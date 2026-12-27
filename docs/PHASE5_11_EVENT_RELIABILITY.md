# Phase 5.11 — Transactional event delivery reliability

## Delivered

- Added the `integration_event_outbox` PostgreSQL table with a unique delivery key, immutable event payload, event kind, delivery status, attempt count, next-attempt time, lease token, lease expiry, last error and publication timestamp.
- API test events and source provider webhook events now stage their outbox record in the same database transaction as the IntegrationEvent record. The API no longer depends on a synchronous RabbitMQ publish succeeding before it can accept a durably stored event.
- Added a background outbox relay to the dedicated event worker. It claims batches using PostgreSQL `FOR UPDATE SKIP LOCKED`, publishes with RabbitMQ publisher confirms and marks each delivery published only after confirmation.
- Relay leases recover rows left in `publishing` after a worker crash. Failed broker attempts are returned to pending with exponential retry delay (1, 2, 4 ... seconds, capped at 15 minutes).
- Outbox publication uses one confirmed RabbitMQ connection per batch rather than a new connection per event.
- Event consumers now acknowledge duplicate deliveries after the corresponding IntegrationEvent is already in a terminal completed/held state.
- Event status API reports pending/publishing/published outbox counts, and the dashboard shows pending outbox deliveries.
- Added Alembic revision `20261221_0011` and tests for atomic event/outbox persistence, transient publish failures, confirmed publication and expired lease recovery.

## Delivery semantics and limits

The outbox provides durable, at-least-once publication, not end-to-end exactly-once processing. A crash can occur after RabbitMQ confirms a message but before PostgreSQL records it as published; the lease will later expire and the relay may publish the same event again. Completed-event checks reduce repeat handling after a completed event, but future side-effecting provider handlers must use the existing workspace execution/idempotency ledger (and provider-supported idempotency keys) before making writes. Concurrent duplicate processing across multiple consumer replicas still needs a stronger inbox/claim lease before external side effects are enabled.

The current worker still validates and safely holds source provider product webhooks because the configured destination provider sandbox is read-only. The generic event branch records pipeline completion; this milestone does not implement universal CRM/ERP data synchronization or enable business writes.

## Deployment notes

- Apply Alembic revision `20261221_0011` to PostgreSQL before deploying code that queries the outbox table. Local development with `AUTO_CREATE_DB_TABLES=true` can create the missing table, but production must use reviewed migrations.
- Rebuild and restart the API and worker images after deployment.
- Verify `GET /api/v1/events/status` reports broker connected, all expected consumers and outbox counts.
- Run the event pipeline acceptance test and the failure/DLQ recovery test.
- Do not delete RabbitMQ, PostgreSQL or Redis volumes during this rollout.