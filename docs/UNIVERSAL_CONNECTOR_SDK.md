# SyncCore Universal Connector SDK

## Purpose

SyncCore is a vendor-neutral integration platform. Its central engine must not depend on a particular business application, vendor or API schema.

A connector plugin is the boundary between an external API and SyncCore's shared contracts. External authentication, endpoint paths, pagination, webhook signatures, rate limits, transport errors and data representations belong inside that plugin. Workspace isolation, credential ownership, canonical mapping, orchestration, idempotency, audit and execution policy belong to SyncCore.

The SDK defines the integration contract; it does not automatically connect every SaaS product. An external system needs either a compatible Generic REST profile or a separately implemented and tested connector plugin.

## Shared contract

backend/app/core/connector_contracts.py defines:
- ConnectionContext: workspace ID, connection ID, provider key, external account ID, non-secret configuration and an opaque credential reference.
- ConnectionCheck: remote account verification result and granted scopes.
- ConnectorPage: bounded records, pagination cursor and metadata.
- ReadConnector: minimum verify_connection() and fetch() contract.
- SchemaDiscoveryConnector: optional provider schema-discovery capability.
- WebhookIngestionConnector: optional signature-verification and normalized webhook-parsing capability.
- WriteConnector: optional destination-write protocol. Implementing it does not bypass execution authorization or safety gates.
- ConnectorEventEnvelope: shared event shape for webhook and polling sources.

A connector returns provider-neutral results. It must never place credentials in logs, event envelopes, schema snapshots or audit metadata.

## Plugin registration

backend/app/core/connector_sdk.py defines:
- ConnectorManifest: provider key, display name, category, semantic version, supported entities, authentication methods and declared capabilities.
- ConnectorPluginRegistry: explicit registration of trusted connector factories.
- Per-connection construction that verifies provider identity and multi-account safety, then passes an immutable credential mapping resolved by the server.

Plugins are registered by trusted application code at startup. SyncCore does not import arbitrary Python modules, execute uploaded code or trust a provider name submitted by a client.

Example manifest:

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

The factory receives a ConnectionContext and server-resolved workspace credentials only after membership and connection ownership checks.

## Shared event envelope

ConnectorEventEnvelope provides normalized transport fields independent of an external system: workspace and connection identity, provider and canonical entity type, external record identity and provider event identity, event type, source and schema version, occurrence and receive timestamps, trace ID, canonical payload and deterministic workspace-scoped idempotency key.

Non-canonical source information can be retained under an extensions object. Credentials, authorization headers and transport secrets must never be included.

## Capability declarations

Capabilities are explicit. A connector may support reads without writes, polling without webhooks, or schema discovery without bulk export. Read capability never implies write admission.

Capability identifiers include read, schema_discovery, webhook_ingestion, polling, write, bulk_read, idempotent_write, source_version and optimistic_concurrency.

A connector may only be shown as ready for capabilities it implements and has passed contract tests for.

## Security requirements

1. Resolve secrets only through SyncCore's server-side credential resolver and configured secret store.
2. Keep credentials out of ConnectionContext.configuration; that object is non-secret.
3. Verify that the authenticated remote account matches the selected workspace connection.
4. Enforce workspace, entity and operation scopes.
5. Bound request size, page size, concurrency and provider rate.
6. Verify webhook signatures and replay identity when webhooks are supported.
7. Treat external record IDs as local to their source system. Never match IDs across systems without an approved semantic identity rule.
8. Do not enable writes until provider schema, tenant binding, idempotency, atomic version/conflict checks and read-back reconciliation are qualified.
9. Never blindly retry an unknown write outcome. Persist a reconciliation-required state.
10. Test with mocked APIs and, where available, authorized sandbox accounts.

## Conformance tests

Each plugin should test credentials, remote account identity, bounded pagination, provider errors and rate limits, schema discovery, event signature/replay handling, canonical normalization, source-version behavior and destination-write safety where applicable.

The SDK test suite covers manifest validation, duplicate registration, provider-context isolation, immutable credentials, shared protocol conformance and event-envelope validation/idempotency.

## Current bundled connector scope

| Connector | Code status | Scope |
|---|---|---|
| Generic REST | Bundled; read-only | Workspace credentials, operator-approved HTTPS hosts, configured relative entity paths, bounded JSON reads and schema discovery |
| Additional application connectors | Not bundled | Must be independently implemented and registered as trusted SDK plugins |

Generic REST is registered only when SYNCCORE_GENERIC_REST_ALLOWED_HOSTS contains exact approved public DNS hostnames. It supports bearer tokens, API-key headers, HTTP Basic and OAuth2 client-credentials tokens acquired from a relative token path on the same approved host. OAuth2 credentials are resolved from the workspace secret store; access tokens are short-lived in-memory cache entries. Authorization-code and refresh-token grants are not implemented.

Requests are read-only GETs, bounded to 100 records and 5 MiB per response, use limit/offset paging, block redirects, disable environment proxy inheritance and reject non-public DNS resolutions. Token responses are bounded to 64 KiB. These application checks do not replace production egress firewall rules.

Generic REST schema discovery stores field names, observed types, schema hash/version and sample count, not record values or secrets.

## Current limitations and extension path

The current application startup registers the Generic REST baseline only. The SDK has an explicit trusted plugin registration API, but an external package discovery/install mechanism is not yet implemented. External plugins are therefore not automatically available until trusted application startup code registers their manifests and factories.

The next extension work is to add that controlled plugin loading mechanism and qualify each connector separately. No external vendor is part of the bundled core, and no connector catalog entry should imply that a system is connectable before its plugin is installed, configured and verified.