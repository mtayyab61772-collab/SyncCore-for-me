# Universal Snapshot Safety Ledger

## Purpose

Persist content-specific fingerprints for source and destination data used by a universal sync preview. Repeated plans can safely identify unchanged operations, while material changes require a new review.

## Fingerprints

- Source snapshot hash: canonical source record and declared source-version metadata.
- Target snapshot hash: destination record and any adapter-declared source version.
- Mapping profile hash: exact approved source mapping rules.
- Target schema hash: sanitized target schema snapshot.
- Payload hash: deterministic canonical destination staging payload.

The ledger does not interpret one connector's version field names in the universal service. A connector normalizes its version metadata through the shared SDK result contract.

## Safety boundary

The ledger creates review-only operations. It does not perform provider mutations. A writer must separately prove account binding, entity schema, idempotency, atomic concurrency and read-back reconciliation before execution can be admitted.
