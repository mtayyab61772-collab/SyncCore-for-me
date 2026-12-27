# Phase 5.20 — Universal entity event-to-preview routing

Date: 24 December 2026

## Objective

Generalize the existing durable event-to-sync-preview pipeline beyond Product v1 while preserving workspace isolation, trigger idempotency, provider capability checks and read-only execution boundaries.

## Implemented

- Added `app.services.provider_entity_capabilities` as the shared backend capability matrix used by manual sync planning, event-route creation, event-route validation and the worker-side trigger enqueuer.
- Event route requests now accept canonical entity keys from the existing universal entity registry. Unknown canonical entities are rejected.
- A route is accepted only when both verified source and target connections expose a bounded read path for that entity.
- The event worker's routing service now matches normalized event entities against the source provider's capability map and only enqueues triggers if the target provider also supports that entity.
- Trigger uniqueness remains one trigger per (integration event, route). Broker redelivery does not duplicate a planning intent.
- The trigger API now sends the route's canonical entity type to the same bounded universal sync planner used for manual plans; it no longer hardcodes Product.
- The Event Sync Routes dashboard now offers provider-aware source/target choices and the intersection of supported canonical entities.
- No model schema changes or migrations were required.

## Event preview flow

1. A normalized event is accepted and durably stored in the existing workspace event/outbox flow.
2. The worker consumes the event and checks its workspace, source connection, canonical entity and enabled route.
3. A durable, idempotent preview trigger is created only if both verified providers support the entity.
4. A workspace member may request a plan for that trigger.
5. The API reloads bounded source and target samples and runs the same universal mapping/identity-candidate planner.
6. The resulting sync run remains review-only; no destination writes are issued.

## Verification

- Focused regression covers the existing Product/source provider→destination provider route, duplicate delivery, invalid entity/workspace/connection conditions, HubSpot→ERPNext Contact trigger creation, provider/entity mismatch rejection, and Contact trigger planning through the universal planner.
- Focused event routing + event API + manual planner regression: **17 passed**.
- Full-suite, frontend build and runtime deployment verification are recorded in the development status after completion.

## Explicit limits

- The pipeline routes normalized workspace events. This does not mean native signed webhooks are implemented for every provider. source provider has the existing webhook receiver path; WooCommerce, ERPNext, HubSpot and destination provider still need provider-native webhook/event ingestion, authentication/signature verification, retry policy and sandbox tests before claiming native real-time coverage.
- destination provider remains a public read-only sandbox. The adapters used by planning remain read-only.
- This phase creates preview intents and plans only. It does not execute destination writes, enable connection synchronization or bypass human approval.
- A matching event is a planning signal, not a trusted destination record. The planner re-reads bounded source/target data and uses approved canonical mapping rules.
- No customer business records were changed and no Git commit or push was performed.