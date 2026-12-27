# SyncCore Phase 3.2 — Schema Discovery, Persistence and Approval Workflow

Status: implemented and locally verified on 17 December 2026.

## Scope delivered

This milestone connects the deterministic Semantic Mapping Engine foundation to the existing application:

- Sample-based schema discovery for the existing read-only source provider and destination ERP connector adapters.
- Persistent semantic concepts and workspace-owned schema snapshots.
- Persistent, versioned mapping rules with explicit approval state.
- Approval/rejection audit records.
- Authenticated FastAPI endpoints.
- A dashboard page for selecting a workspace, discovering schemas, reviewing mappings, approving/revoking rules and inspecting canonical previews.

## Persistence

Alembic revision: `20261217_0002` (depends on `20261216_0001`).

New tables:
- `semantic_concepts`: versioned canonical concept definitions.
- `semantic_schema_snapshots`: workspace, provider, entity, observed field structure, schema hash and discovery metadata.
- `semantic_mapping_rules`: workspace-scoped source-to-concept rules, transformation operations, version and approval metadata.
- `semantic_mapping_approval_audit`: append-only approval/rejection decisions.

The migration creates only the new tables and is non-destructive on downgrade. It was tested as part of the migration suite against a temporary SQLite database. A configured customer PostgreSQL database was not available in the local environment.

## Schema discovery behavior

- `source provider`: samples up to 25 products using the existing source provider Admin GraphQL connector.
- `destination_provider`: samples up to 25 destination provider `A_Product` records with description, plant and unit expansions.
- Schema analysis records field paths, observed JSON types, nullable markers, sample count and a deterministic SHA-256 schema hash.
- Raw product/customer/business values are not stored in schema snapshots.
- destination and source providers source access remains read-only.
- Discovery is sample-based rather than a complete vendor metadata/introspection implementation.

Only providers with working adapters are available for discovery. external ERP application is not represented as a live connector.

## API reference

All endpoints require a valid externally issued Bearer JWT. The identity must have active membership in the requested workspace.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/v1/workspaces/{workspace_id}/semantic-mapping/concepts` | Read persisted canonical concepts |
| POST | `/api/v1/workspaces/{workspace_id}/semantic-mapping/discover/{provider}` | Discover and persist provider schema |
| GET | `/api/v1/workspaces/{workspace_id}/semantic-mapping/schemas` | List schema snapshots |
| GET | `/api/v1/workspaces/{workspace_id}/semantic-mapping/rules` | List workspace mapping rules |
| POST | `/api/v1/workspaces/{workspace_id}/semantic-mapping/rules?provider=source provider` | Create a pending custom rule |
| POST | `/api/v1/workspaces/{workspace_id}/semantic-mapping/rules/{rule_id}/approval` | Approve or reject a rule |
| GET | `/api/v1/workspaces/{workspace_id}/semantic-mapping/approval-history` | Read approval audit history |
| POST | `/api/v1/workspaces/{workspace_id}/semantic-mapping/preview/{provider}` | Run a read-only canonical mapping preview |

Approval request example:

    {
      "approved": true,
      "note": "Confirmed by the workspace data owner."
    }

Only workspace owners and admins can create or approve/reject rules. Rejected rules have a distinct persisted state and are treated as mapping errors if their source data appears. Workspace members can read schemas, concepts, rules and audit history. All queries are scoped to the authenticated workspace.

## Dashboard

A new **Semantic Mapping Engine** page provides:
- Externally issued access-token input (kept in page memory, not browser storage).
- Authorized workspace loading and selection.
- source/destination providers schema discovery and schema field inspection.
- Provider-specific mapping-rule review, custom exact-path rule creation, and approval/rejection/revocation.
- Canonical mapping preview with status, issues and zero-write indication.
- Approval decision history.

The page does not issue JWTs. Workspace APIs remain fail-closed until the JWT secret, issuer and audience are configured and a valid access token is supplied.

## Verification

- Backend: 79 passed, 1 skipped.
- Frontend: `npm run build` completed successfully.
- The API workflow test uses an isolated SQLite database and a mocked source provider connector to exercise discovery persistence, workspace access, owner/admin approval, audit history and mapping preview.
- Live external connector discovery and production PostgreSQL migration have not been verified because local database, JWT, source and destination providers settings are currently absent.

## Important operational boundary

The existing source and destination providers clients still obtain credentials from application configuration. They do not yet load credentials through each workspace's `IntegrationConnection.credential_ref`. Therefore, workspace scoping currently protects semantic definitions and approvals, but provider authentication is not yet independently scoped per customer. Do not enable multi-customer production use until credential resolution is implemented.

No automatic write/synchronization operation is included in this milestone. Pending and rejected rules are never applied.