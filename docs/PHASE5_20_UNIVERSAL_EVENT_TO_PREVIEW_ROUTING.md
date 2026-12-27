# Universal Event-to-Preview Routing

## Purpose

Route normalized workspace events into durable, idempotent preview triggers without coupling the event engine to any external vendor's webhook format.

## Architecture

- A connector plugin validates its own transport event and converts it to the shared event envelope.
- SyncCore persists the normalized event and its transactional outbox record.
- The event routing service matches workspace routes by source connection and canonical entity type.
- The trigger worker creates a review-only planning intent using the universal sync planner.
- Duplicate event deliveries are handled by stable workspace-scoped event identities.

## Current boundary

The normalized event pipeline is universal. Native webhook signatures and event subscription management are connector capabilities and must be implemented by individual installed plugins. The bundled Generic REST adapter is read-only polling only; it does not claim universal webhook support. No destination writes are enabled.
