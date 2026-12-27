# Universal Multi-Entity Sync Planning

## Purpose

Extend read-only planning beyond a single product-specific flow. The planner uses canonical entity identifiers and explicit source/target mapping rules rather than a hard-coded list of applications.

## Architecture

- Workspace connections store the trusted connector manifest capability snapshot.
- The source and destination connectors each declare the canonical entities they can read.
- Sync orchestration offers only the intersection of those declared entities.
- Mapping rules are workspace-scoped, versioned and explicitly approved.
- Identity candidates are produced only from approved canonical identity concepts and remain review-only.
- Incomplete samples, duplicate identifiers and missing mappings require review.

## Current boundary

The planning engine is provider-neutral, but the bundled runtime currently includes only the Generic REST baseline adapter. Other applications need separately installed connector plugins with verified read and entity capabilities. This milestone does not enable destination writes or automatic synchronization.

## Verification

Tests should use neutral connector fixtures with explicit manifest capability snapshots. Fixture record identities use the shared external_id, record_id, id or key fields, not transport-specific fields.
