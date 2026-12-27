# SyncCore Universal Connector SDK

## Purpose

SyncCore is a vendor-neutral integration platform. Its central engine must not depend on a particular business application, vendor or API schema. External authentication, endpoint paths, pagination, webhook signatures, rate limits, transport errors and data representations belong inside independent connector plugins.

The SDK defines the integration contract; it does not automatically connect every SaaS product. An external system needs either a compatible Generic REST profile or a separately implemented and qualified connector plugin.

## Shared contract

`backend/app/core/connector_contracts.py` defines:
- `ConnectionContext`: workspace ID, connection ID, provider key, external account ID, non-secret configuration and opaque credential reference.
- `ConnectionCheck`: remote account verification and granted scopes.
- `ConnectorPage`: bounded records, pagination cursor and metadata.
- `ReadConnector`: required `verify_connection()` and `fetch()` contract.
- Optional schema-discovery, webhook-ingestion, event and destination-write contracts.

Connector code must never place credentials in logs, event envelopes, schema snapshots or audit metadata.

## Trusted external package contract

The runtime discovers Python package entry points in the `synccore.connectors` group. An installed connector distribution declares one entry point whose **name is its normalized provider key** and whose loaded object is a zero-argument callable. Calling that callable returns an SDK `ConnectorPlugin` containing a `ConnectorManifest` and a connector factory.

Example `pyproject.toml` for an independently maintained package:

    [project.entry-points."synccore.connectors"]
    example_crm = "example_synccore_plugin:build_plugin"

Example plugin module:

    from app.core.connector_sdk import ConnectorManifest, ConnectorPlugin

    def build_plugin():
        manifest = ConnectorManifest(
            provider="example_crm",
            display_name="Example CRM",
            category="crm",
            version="1.2.3",
            entities=("contacts", "companies"),
            auth_methods=("oauth2",),
            capabilities=("read", "schema_discovery"),
            multi_account_safe=True,
        )
        return ConnectorPlugin(manifest, build_connector)

The plugin's `build_connector(context, credentials)` factory receives a workspace-scoped context and an immutable mapping of server-resolved credentials. The package must implement the shared connector protocol. Plugin packages should depend on a separately published, versioned SDK distribution in production; the example imports illustrate the contract, not an invitation to copy SyncCore's application package into third-party projects.

## Operator allowlist and trust boundary

No arbitrary package is loaded from a client request or workspace setting. Deployment administrators explicitly pin each permitted provider to an installed distribution name and exact distribution version using:

    SYNCCORE_TRUSTED_CONNECTOR_PLUGINS=example_crm=example-synccore-plugin@1.2.3

Multiple entries are separated by semicolons. The provider must match the entry-point name; the installed distribution name and version must match the configured pin; exactly one matching entry point must exist; and the returned plugin manifest must match the provider identity. Invalid or ambiguous configuration fails closed.

**Security boundary:** Python entry points execute package code inside the SyncCore backend process. The allowlist is an installation/trust control, not a sandbox. Only install reviewed packages from trusted sources, pin exact versions, protect the deployment environment file, and restart/redeploy after package or allowlist changes. Do not permit workspace users to install packages or edit this setting. Untrusted third-party code requires a separate process/container isolation design before it can be supported.

## Registration and capability rules

- Registration is explicit and duplicate provider keys are rejected.
- Provider context must match the requested plugin.
- Plugins must declare multi-account safety before they can be constructed for workspace connections.
- Credentials are copied into an immutable mapping before being passed to the factory.
- A write-capable manifest must declare read, idempotent write, source version and optimistic concurrency; the returned connector must also implement the destination-write contract.
- A read capability never implies write admission. The universal execution authorization and safety gates remain mandatory.

Capabilities include `read`, `schema_discovery`, `webhook_ingestion`, `polling`, `write`, `bulk_read`, `idempotent_write`, `source_version` and `optimistic_concurrency`.

## Workspace and credential security

1. Resolve secrets only through SyncCore's server-side credential resolver and configured secret store.
2. Keep credentials out of `ConnectionContext.configuration`; that object is non-secret.
3. Verify that the authenticated remote account matches the selected workspace connection.
4. Enforce workspace, entity and operation scopes.
5. Bound request size, page size, concurrency and provider rate.
6. Verify webhook signatures and replay identity when webhooks are supported.
7. Treat external record IDs as local to their source system.
8. Do not enable writes until schema, tenant binding, idempotency, version/conflict checks and read-back reconciliation are qualified.
9. Never blindly retry an unknown write outcome.
10. Test against mocked APIs and authorized sandbox accounts.

## Conformance testing

Every plugin should pass tests for manifest validity, credential handling, remote account identity, workspace isolation, bounded pagination, provider errors/rate limits, schema discovery, webhook signature/replay handling, canonical normalization, source-version behavior and destination-write safety where applicable.

The SyncCore test suite includes a trusted entry-point loader test suite for exact distribution/version allowlisting, duplicate and ambiguous entries, unapproved packages, manifest identity and plugin initialization failures.

## Current bundled connector scope

| Connector | Code status | Scope |
|---|---|---|
| Generic REST | Bundled; read-only | Workspace credentials, operator-approved HTTPS hosts, configured relative entity paths, bounded JSON reads and schema discovery |
| External SDK plugins | Loader implemented; no external package currently approved/bundled | Only exact administrator-allowlisted installed distributions can be registered |

Generic REST is registered only when `SYNCCORE_GENERIC_REST_ALLOWED_HOSTS` contains exact approved public DNS hostnames. It supports bearer tokens, API-key headers, HTTP Basic and OAuth2 client credentials. Requests are read-only GETs, bounded to 100 records and 5 MiB per response, block redirects, disable environment proxy inheritance and reject non-public DNS resolutions. These application checks do not replace production egress firewall rules.

## Current limitations and next work

- No third-party connector package is currently installed and allowlisted in this deployment.
- The loader is in-process and does not sandbox package code.
- Plugin lifecycle operations (admin UI/API, health state, enable/disable, upgrade and removal workflows) are not implemented yet.
- Package signature verification, hash pinning/lockfile enforcement and isolated worker execution remain production hardening items.
- No external provider is considered connectable until its package is installed, approved, registered, configured and verified.
