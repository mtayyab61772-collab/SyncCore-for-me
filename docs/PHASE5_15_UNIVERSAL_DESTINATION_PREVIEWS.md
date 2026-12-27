# Phase 5.15 — Universal destination payload previews

## Objective

Extend the Phase 5.14 provider-neutral canonical entity model through a deterministic canonical-to-destination staging preview. The initial implementation deliberately remains preview-only because a target schema supplied by a workspace operator is not evidence that a live provider accepts that payload.

## Delivered

- Added `app/services/universal_destination_payloads.py`, a deterministic destination mapper that supports the registered canonical entity catalog rather than only Product v1.
- Added authenticated, workspace-scoped API routes under `/api/v1/workspaces/{workspace_id}/universal-sync`:
  - `GET /profiles/{provider}/{entity_type}/rules`
  - `POST /profiles/{provider}/{entity_type}/rules`
  - `POST /profiles/{provider}/{entity_type}/rules/{rule_id}/approval`
  - `POST /payload-previews/{provider}/{entity_type}`
- Reused the existing `DestinationMappingRule` and append-only approval audit model. Rules are segregated by workspace, destination provider and canonical entity.
- Validates canonical entity/version, source canonical paths, target field paths, target field types, required target fields, explicit transformations and approved rule status.
- Supports deterministic exact-path transforms: trim, whitespace normalization, upper/lowercase, decimal conversion and integer conversion. Email, currency, URL, date and timezone-aware datetime values receive type checks.
- Enforces a maximum 256 KiB canonical input, 500 target schema fields and 500 mapping rules per preview.
- Added a dashboard workbench in Workspace Connections for selecting an entity/provider, supplying canonical record JSON and a target schema, creating/approving mappings and inspecting preview output.
- Added service and API regression tests for contact and inventory-balance records, approvals, required fields, cross-entity path rejection, target schema allowlisting, invalid email values, decimal transforms and workspace isolation.

## Safety and current boundaries

- Target schema is workspace-supplied and is labelled `workspace_supplied_preview_schema_unverified`. It is not discovered from or verified against a live writable provider API.
- Destination payloads are SyncCore staging contracts, not provider API request bodies.
- No provider API call, external business record write, scheduled sync or event-driven write is performed by this milestone.
- API preview output is returned synchronously and is not persisted as a `WorkspaceSyncPayloadPreview`; that existing persisted run workflow remains Product v1.
- Existing Product v1 payload preview and controlled execution remain unchanged.
- Event-to-sync route creation and event trigger planning still support Product v1 only. Other entity types must not be treated as automatically synchronized merely because their mapping can now be previewed.
- No database migration is required because the existing destination mapping model already includes `entity_type`.

## Required next work

1. Add verified destination schema discovery for each write-capable provider and bind destination rule approval to a schema version/hash.
2. Build entity-specific source adapters and canonical record retrieval for the selected entity.
3. Add durable, entity-aware sync plans and event triggers.
4. Implement actual destination request serializers and provider-specific write adapters behind existing approval, idempotency, version-snapshot, target-lock and kill-switch safeguards.
5. Run sandbox end-to-end tests for each provider/entity pair before advertising it as writable.