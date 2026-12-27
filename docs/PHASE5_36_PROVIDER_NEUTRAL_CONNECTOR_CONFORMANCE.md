# Phase 5.36 — Provider-Neutral Connector Conformance & Sandbox Harness

Date: 26 December 2026

## Objective

Provide one reusable qualification suite for adapters that implement the
SyncCore connector contracts. The objective is to validate the universal
connector interface, not to add a new vendor integration or expand the
production provider catalog.

## Implemented

- Added a deterministic in-memory SandboxReadConnector under backend/tests.
  It supports sample contacts and products, deterministic offset pagination,
  schema metadata discovery and strict workspace/connection/account binding.
- The sandbox makes no network calls, consumes no provider credentials, is
  read-only and is not registered in the production connector registry.
- Added ConnectorConformanceCase and ReadConnectorConformance as reusable
  pytest test support. An adapter-specific test module can subclass the suite
  and provide a fixture built with mocked transport or an explicitly
  authorized provider sandbox.
- The shared suite checks manifest/context/adapter identity, read capability,
  external account verification, rejection of foreign workspace and
  connection contexts, bounded page size, pagination cursor progression and
  termination, schema-discovery claims, and optional webhook/write contract
  declarations.
- No destination write method is called. Declaring write capability is checked
  structurally only; the suite does not authorize or dispatch writes.

## Architecture boundaries

- No destination provider or source provider source integration has been reintroduced.
- No other provider adapter, credential configuration, production connector
  registration, database schema, migration, dashboard, Docker service or
  provider write policy is changed by this phase.
- The sandbox is test-only and must never be advertised as a customer
  integration.
- New adapter test modules should reuse ReadConnectorConformance instead of
  creating a separate basic-read qualification suite.
- Real provider testing must use deterministic HTTP mocks or a customer-
  authorized development/sandbox tenant, never an arbitrary production account.

## Verification

- Focused conformance + SDK tests: 17 passed.
- Full backend regression: **246 passed** in 59.05 seconds.
- Python compileall and git diff --check: passed; only existing Windows LF-to-CRLF working-copy notices were emitted.
- No database migration, Docker rebuild/redeployment, live external API call,
  credential change, provider mutation, Git commit or push was performed.