# SyncCore Universal Connector SDK

## Purpose

SyncCore is a vendor-neutral business integration platform. Its central engine must not depend on a particular CRM, ERP, ecommerce provider, warehouse system, transport platform or accounting package.

A provider adapter is the boundary between one external product's API and SyncCore's shared connector contract. Provider-specific authentication, endpoint paths, pagination, webhook signatures, rate limits, error handling and field representations belong inside that adapter. Workspace isolation, credential ownership, mapping approvals, orchestration, idempotency, audit and execution policy belong to SyncCore.

The SDK is the contract and registration foundation. It does not make every SaaS product connect automatically. A real provider still needs an adapter that implements and tests the APIs and authentication that product exposes.

## Shared contract

backend/app/core/connector_contracts.py defines:

- ConnectionContext: workspace ID, connection ID, provider key, external account ID, non-secret configuration and an opaque credential reference.
- ConnectionCheck: authenticated connection result and granted scopes.
- ConnectorPage: bounded records, pagination cursor and metadata.
- ReadConnector: minimum verify_connection() and fetch() contract.
- SchemaDiscoveryConnector: optional provider schema discovery capability.
- WebhookIngestionConnector: optional signature verification and normalized webhook parsing capability.
- WriteConnector: optional upsert capability. Implementing it does not bypass SyncCore's execution authorizations or safety gates.
- ConnectorEventEnvelope: shared event envelope for webhook and polling sources.

A connector must return provider-neutral result types. It must not write credentials to logs, event envelopes, schema snapshots or audit metadata.

## Plugin registration

backend/app/core/connector_sdk.py defines:

- ConnectorManifest: provider key, display name, category, semantic version, supported entities, authentication methods and declared capabilities.
- ConnectorPluginRegistry: explicit registration of trusted connector factories.
- A per-connection creation method that verifies provider identity and multi-account safety, then passes an immutable copy of server-resolved credentials to the factory.

Plugins are registered by application code at startup. SyncCore does not import arbitrary Python modules, execute uploaded code or trust provider names submitted by a client.

Example shape:

    manifest = ConnectorManifest(
        provider="example_crm",
        display_name="Example CRM",
        category="crm",
        version="1.0.0",
        entities=("contact", "company"),
        auth_methods=("oauth2",),
        capabilities=("read", "schema_discovery", "webhook_ingestion"),
        multi_account_safe=True,
    )
    registry.register(manifest, build_example_crm_connector)

The factory receives a ConnectionContext and a read-only mapping of credentials that were resolved on the server after workspace membership and connection ownership checks.

## Shared event envelope

ConnectorEventEnvelope provides a normalized transport shape independent of source vendor:

- workspace and connection identity
- provider and entity type
- external record identity
- provider event identity and event type
- source version and schema version
- event occurrence and receive timestamps
- trace ID
- canonical payload and a deterministic workspace-scoped idempotency key

Provider-only data that does not map to a canonical concept can be retained under an extensions object. Provider credentials, authorization headers and transport secrets must never be included.

The envelope is not a substitute for canonical business models. Product, customer, order, invoice, inventory, shipment and other entity schemas still need versioned field definitions and approved mapping rules.

## Capability declarations

Capabilities are explicit. A provider can support read without write, polling without webhooks, or schema discovery without bulk export. The registry must not infer write support from read support.

Current supported capability identifiers are:

- read
- schema_discovery
- webhook_ingestion
- polling
- write
- bulk_read
- idempotent_write
- source_version

A connector may only be shown as production-ready for the capabilities it implements and has passed contract tests for.

## Security requirements for adapter authors

1. Resolve secrets only through SyncCore's server-side credential resolver and configured secret store.
2. Keep credentials out of ConnectionContext.configuration; configuration is non-secret.
3. Verify that the authenticated remote account matches the workspace connection that was requested.
4. Respect workspace, entity and operation scopes.
5. Set bounded request/page sizes and provider-aware rate limits.
6. Use verified webhook signatures and replay protection when webhooks are supported.
7. Treat provider IDs as provider-specific. Never equate IDs across systems without an approved semantic mapping.
8. Do not enable writes until the provider supports the required preflight, idempotency, version/conflict checks and read-back reconciliation.
9. Do not retry uncertain write outcomes blindly. Use an explicit reconciliation-required state.
10. Add tests using mocked providers and, where possible, authorized provider sandbox accounts.

## Contract test expectations

Each adapter must test:

- valid and invalid credentials
- remote account identity mismatch
- bounded pagination and cursor behavior
- provider errors, rate limits and timeouts
- schema discovery and schema version changes
- webhook signature failure and duplicate delivery, where supported
- canonical normalization of representative records
- source-version / conflict behavior, where supported
- destination field allow-lists, write authorization and read-back, where writes are implemented

The SDK tests currently exercise manifest validation, duplicate registration, provider-context isolation, immutable credentials, plugin contract conformance and event-envelope validation/idempotency.

## Current adapter status (active code scope, verified 26 December 2026)

| Adapter | Current code status | Scope |
|---|---|---|
| Generic REST | Implemented, read-only | Workspace credentials, operator-approved exact HTTPS host, configured entity paths, bounded JSON reads and schema discovery |
| WooCommerce | Workspace adapter, read-only | Products and orders; bounded REST reads and schema discovery |
| ERPNext | Workspace adapter, read-only | Allowlisted DocTypes; bounded GET reads and schema discovery |
| HubSpot | Workspace adapter, read-only | Contacts and companies; bounded CRM reads and schema discovery |
| Salesforce | Workspace adapter, read-only | Contacts and companies; bounded REST reads and schema discovery |
| Zoho Inventory | Partial client | Not fully integrated into the workspace connector SDK |
| BigCommerce | Planned | No active workspace adapter |

Only adapters registered by trusted application code can be created through the workspace SDK. A provider catalog entry does not by itself prove that a provider is connectable or production-qualified. Read support never implies write support.

The current workspace adapter factories construct Generic REST, WooCommerce, ERPNext, HubSpot and Salesforce through the same ConnectorPluginRegistry and ReadConnector contract. Provider-specific HTTP details remain inside each adapter; workspace authorization, credential resolution, canonical mapping, routing and orchestration remain shared.

Generic REST is registered only when the operator sets SYNCCORE_GENERIC_REST_ALLOWED_HOSTS to exact approved public DNS hostnames. Its workspace configuration declares relative entity paths and a response-array key. It supports static bearer tokens, API-key headers, HTTP Basic, and OAuth2 client-credentials tokens acquired from a relative token path on the same approved host. OAuth2 client credentials are resolved from the workspace secret store; access tokens are short-lived in-memory cache entries. Authorization-code and refresh-token grants are not implemented. Requests remain read-only GETs, bounded to 100 records and 5 MiB per response, use limit/offset paging, block redirects, disable environment proxies, and reject DNS resolutions containing non-public addresses. Token responses are bounded to 64 KiB. These application checks do not replace production outbound egress firewall rules.

The Generic REST schema-discovery route resolves credentials from the selected workspace connection and persists a sanitized SemanticSchemaSnapshot linked to that connection. It stores field names, observed types, schema hash/version and sample count, not record values or secrets.

The workspace admission API rejects partial and planned providers unless they are marked implemented/read_only, multi-account ready and configured for workspace_connection mode. Generic REST additionally requires the operator host allowlist and a registered SDK plugin. An incomplete catalog entry cannot be registered as a usable workspace connection.

## Next implementation sequence

1. Complete Phase 5.36: maintain a deterministic in-memory sandbox connector and reusable provider-neutral conformance suite. New adapters should reuse this suite before being considered qualified.
2. Expand the protocol/configuration-driven connector layer where standard REST, GraphQL, OAuth, webhook or polling behavior can be described without provider-specific code.
3. Add a dedicated adapter only when a vendor's API, authentication, pagination, event or data contract cannot safely be expressed through the generic protocol/configuration layer.
4. Generalize canonical entities and schema/mapping versioning beyond Product v1, including customer, order, invoice, inventory and shipment contracts.
5. Make workspace connection creation, schema discovery, routing and sync UI consume registered manifests rather than hard-coded provider switches.
6. Add durable scheduled polling, webhook subscriptions, queue routing and explicit one-way/two-way flow policies per declared capability.
7. Add end-to-end tests between independent adapters, including failure recovery, ordering, conflict handling and reconciliation.
8. Validate production PostgreSQL, managed secret manager/KMS, queue durability, monitoring, deployment, network egress restrictions and backup/restore operations.

This document describes the adapter architecture and actual implementation boundaries; it is not a declaration that every listed adapter is production-ready.