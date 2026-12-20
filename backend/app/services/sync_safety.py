"""Deterministic hashes and operation identity for Phase 5.3 safety checks."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable


def stable_hash(value: Any) -> str:
    """Hash JSON-compatible data using a stable serialization."""
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_target_snapshot_hash(*, provider: str, canonical_snapshot: Any, provider_version: str | None) -> str:
    """Fingerprint canonical target data and, for Shopify, its provider version."""
    if provider.strip().lower() == "shopify":
        return stable_hash({
            "canonical_snapshot": canonical_snapshot,
            "provider_version": provider_version,
        })
    return stable_hash(canonical_snapshot)


def _rule_fingerprint(rule: Any) -> dict[str, Any]:
    return {
        "id": str(getattr(rule, "rule_id", None) or getattr(rule, "id", "")),
        "provider": getattr(rule, "provider", None),
        "entity_type": getattr(rule, "entity_type", None),
        "source_path": getattr(rule, "source_path", None),
        "concept_id": getattr(rule, "concept_id", None),
        "canonical_path": getattr(rule, "canonical_path", None),
        "target_path": getattr(rule, "target_path", None),
        "transforms": list(
            getattr(rule, "transforms_json", None)
            or getattr(rule, "transforms", [])
            or []
        ),
        "value_map": (
            getattr(rule, "value_map_json", None)
            if getattr(rule, "value_map_json", None) is not None
            else getattr(rule, "value_map", None)
        ),
        "approved": bool(getattr(rule, "approved", False)),
        "approval_status": getattr(rule, "approval_status", None),
        "rejected": bool(getattr(rule, "rejected", False)),
        "version": str(getattr(rule, "version", "")),
    }


def build_mapping_profile_hash(
    *,
    source_provider: str,
    target_provider: str,
    contract_id: str,
    contract_version: str,
    source_rules: Iterable[Any],
    target_rules: Iterable[Any],
    destination_rules: Iterable[Any],
) -> str:
    """Fingerprint every mapping profile that contributes to a candidate."""
    profiles = {
        "source_provider": source_provider,
        "target_provider": target_provider,
        "contract_id": contract_id,
        "contract_version": contract_version,
        "source_rules": sorted(
            (_rule_fingerprint(rule) for rule in source_rules),
            key=lambda item: (str(item["source_path"]), str(item["id"])),
        ),
        "target_rules": sorted(
            (_rule_fingerprint(rule) for rule in target_rules),
            key=lambda item: (str(item["source_path"]), str(item["id"])),
        ),
        "destination_rules": sorted(
            (_rule_fingerprint(rule) for rule in destination_rules),
            key=lambda item: (str(item["target_path"]), str(item["id"])),
        ),
    }
    return stable_hash(profiles)


def build_operation_keys(
    *,
    workspace_id: str,
    source_connection_id: str,
    target_connection_id: str,
    source_provider: str,
    target_provider: str,
    entity_type: str,
    source_record_id: str,
    target_record_id: str,
    payload_hash: str,
    source_snapshot_hash: str,
    target_snapshot_hash: str,
    mapping_profile_hash: str,
) -> tuple[str, str]:
    """Return stable logical and content-specific idempotency keys.

    Run IDs and timestamps are intentionally excluded so a replay in a later
    run retains the same identity. The logical key lets the ledger detect a
    changed payload/profile for the same source-to-target record pair.
    """
    logical_key = stable_hash({
        "workspace_id": workspace_id,
        "source_connection_id": source_connection_id,
        "target_connection_id": target_connection_id,
        "source_provider": source_provider,
        "target_provider": target_provider,
        "entity_type": entity_type,
        "source_record_id": source_record_id,
        "target_record_id": target_record_id,
    })
    idempotency_key = stable_hash({
        "logical_operation_key": logical_key,
        "payload_hash": payload_hash,
        "source_snapshot_hash": source_snapshot_hash,
        "target_snapshot_hash": target_snapshot_hash,
        "mapping_profile_hash": mapping_profile_hash,
    })
    return logical_key, idempotency_key