# Phase 5.37 — Generic REST OAuth2 Client Credentials

## Objective

Extend the existing provider-neutral Generic REST connector with a standard OAuth2 machine-to-machine authentication profile. This is an extension of the current adapter, not a second connector framework.

## Implemented

- Added `oauth2_client_credentials` as a Generic REST authentication profile.
- Reads the client ID and client secret from the existing workspace-scoped encrypted credential store. Credentials remain outside non-secret connection configuration.
- Exchanges credentials using the OAuth2 `client_credentials` grant against a relative token path on the same operator-allowlisted HTTPS API host.
- Optional scopes are configured as non-secret connection metadata.
- Rejects absolute/cross-host token URLs, query strings, fragments, traversal, encoded paths and control characters.
- Disables redirects and environment proxies for token exchange; bounds token responses to 64 KiB and uses the connector timeout.
- Validates Bearer token syntax and expiry fields; caches the access token in adapter memory with a 30-second early-expiry buffer and an async lock to avoid concurrent duplicate exchanges.
- Injects the short-lived access token only into the outbound read request Authorization header. It is not persisted or logged.
- Existing bearer, API-key-header and Basic authentication profiles remain supported.
- Generic REST remains GET-only and read-only. OAuth2 support does not enable writes, arbitrary HTTP methods, refresh-token grants, authorization-code flows or live provider execution.

## Verification

- Generic REST focused tests: **35 passed**.
- Tests cover OAuth token endpoint confinement, required credentials, scope forwarding, concurrent token cache behavior, safe HTTP client settings, and bearer-token attachment to read requests.
- Existing generic REST security, pagination, schema-discovery and workspace-isolation tests remain in the focused suite.
- No database migration was required. No provider account was contacted; HTTP behavior was mocked.
- No live writes, deployment, database mutation, Git commit or push was performed.

## Remaining qualification

- This grant is intended for machine-to-machine APIs. Providers requiring OAuth authorization-code consent, refresh tokens, token endpoints on a separate identity host, custom token exchange formats, or provider-specific signing still need a dedicated, reviewed auth profile.
- Production deployment must continue to enforce outbound network egress restrictions; application DNS checks alone do not eliminate DNS-rebinding/TOCTOU risks.
- Provider adapters and target write capability remain separately qualified. Generic REST continues to advertise read and schema-discovery only.