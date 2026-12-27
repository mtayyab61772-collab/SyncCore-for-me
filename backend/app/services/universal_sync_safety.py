"""Universal multi-entity safety fingerprints and review-only operation candidates."""
from __future__ import annotations

from typing import Any, Iterable

from app.semantic_mapping.universal_engine import UniversalSemanticMappingEngine
from app.services.sync_safety import (
    build_mapping_profile_hash,
    build_operation_keys,
    stable_hash,
)
from app.services.universal_destination_payloads import (
    UniversalDestinationPayloadError,
    build_universal_destination_payload_preview,
)
from app.services.universal_sync_planner import build_universal_sync_plan


_RECORD_ID_KEYS = (
    "external_id", "id", "Id", "name", "Product", "Material", "BusinessPartner",
    "SalesOrder", "PurchaseOrder", "DeliveryDocument", "BillingDocument",
    "PaymentDocument", "employee_number",
)
_PROVIDER_VERSION_KEYS = (
    "updatedAt", "updated_at", "date_modified_gmt", "date_modified",
    "LastChangeDateTime", "LastModifiedDate", "last_modified", "modified", "hs_lastmodifieddate", "version", "Version",
)


def _record_id(record: dict[str, Any]) -> str | None:
    for key in _RECORD_ID_KEYS:
        value = record.get(key)
        if value is None or isinstance(value, (dict, list, bool)):
            continue
        candidate = str(value).strip()
        if candidate and len(candidate) <= 255:
            return candidate
    return None


def _provider_version(record: dict[str, Any] | None) -> str | None:
    if not isinstance(record, dict):
        return None
    for key in _PROVIDER_VERSION_KEYS:
        value = record.get(key)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            result = str(value).strip()
            if result and len(result) <= 100:
                return result
    return None


def _sample_complete(provider: str, response: dict[str, Any]) -> bool:
    data = response.get("data") or {}
    if "has_more" in data:
        return not bool(data.get("has_more"))
    if provider == "woocommerce":
        return not bool(data.get("has_more"))
    # A provider that does not expose an explicit terminal-page indicator is
    # never assumed to have returned a complete sample.
    return False


def _rows(response: dict[str, Any]) -> list[dict[str, Any]]:
    data = response.get("data")
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("Provider response did not contain a bounded item collection.")
    return [item for item in items if isinstance(item, dict)]


def _mapping_by_id(
    *,
    provider: str,
    entity_type: str,
    records: list[dict[str, Any]],
    rules: Iterable[Any],
):
    engine = UniversalSemanticMappingEngine()
    mapped = []
    for record in records:
        record_id = _record_id(record)
        result = engine.map_record(
            provider=provider,
            entity_type=entity_type,
            source_record=record,
            source_record_id=record_id,
            rules=rules,
        )
        if record_id is not None:
            mapped.append((record_id, record, result))
    return {record_id: (record, result) for record_id, record, result in mapped}


def build_universal_safety_candidates(
    *,
    workspace_id: str,
    source_connection_id: str,
    target_connection_id: str,
    entity_type: str,
    source_provider: str,
    target_provider: str,
    source_records: list[dict[str, Any]],
    target_records: list[dict[str, Any]],
    source_rules: list[Any],
    target_rules: list[Any],
    destination_rules: list[Any],
    target_schema: dict[str, Any],
    source_sample_complete: bool,
    target_sample_complete: bool,
) -> dict[str, Any]:
    """Create snapshot-bound universal candidates; never makes them executable."""
    plan = build_universal_sync_plan(
        entity_type=entity_type,
        source_provider=source_provider,
        target_provider=target_provider,
        source_records=source_records,
        target_records=target_records,
        source_rules=source_rules,
        target_rules=target_rules,
        source_sample_complete=source_sample_complete,
        target_sample_complete=target_sample_complete,
    )
    source_by_id = _mapping_by_id(
        provider=source_provider,
        entity_type=entity_type,
        records=source_records,
        rules=source_rules,
    )
    target_by_id = _mapping_by_id(
        provider=target_provider,
        entity_type=entity_type,
        records=target_records,
        rules=target_rules,
    )

    contract_id = str(target_schema.get("contract_id") or "")
    contract_version = str(target_schema.get("version") or "")
    profile_hash = build_mapping_profile_hash(
        source_provider=source_provider,
        target_provider=target_provider,
        contract_id=contract_id,
        contract_version=contract_version,
        source_rules=source_rules,
        target_rules=target_rules,
        destination_rules=destination_rules,
    )
    target_schema_hash = stable_hash(target_schema)
    profile_hash = stable_hash({
        "mapping_profile_hash": profile_hash,
        "target_schema_hash": target_schema_hash,
    })

    items: list[dict[str, Any]] = []
    for candidate in plan["items"]:
        source_id = str(candidate.get("source_record_id") or "")
        target_id = str(candidate.get("target_record_id") or "")
        source_entry = source_by_id.get(source_id)
        target_entry = target_by_id.get(target_id) if target_id else None
        source_result = source_entry[1] if source_entry else None
        target_result = target_entry[1] if target_entry else None

        source_canonical = source_result.canonical if source_result else None
        target_canonical = target_result.canonical if target_result else None
        source_hash = stable_hash({
            "provider": source_provider,
            "entity_type": entity_type,
            "canonical": source_canonical if source_canonical is not None else {"missing": True},
        })
        target_version = _provider_version(target_entry[0]) if target_entry else None
        target_hash = stable_hash({
            "provider": target_provider,
            "entity_type": entity_type,
            "canonical": target_canonical if target_canonical is not None else {"missing": True},
            "provider_version": target_version,
        })

        payload_preview: dict[str, Any] | None = None
        payload_hash = stable_hash({
            "payload": None,
            "target_schema_hash": target_schema_hash,
        })
        if source_canonical is not None:
            try:
                payload_preview = build_universal_destination_payload_preview(
                    provider=target_provider,
                    entity_type=entity_type,
                    canonical=source_canonical,
                    target_schema=target_schema,
                    rules=destination_rules,
                )
                payload_hash = stable_hash({
                    "payload": payload_preview.get("payload") or {},
                    "issues": payload_preview.get("issues") or [],
                    "target_schema_hash": target_schema_hash,
                })
            except UniversalDestinationPayloadError as exc:
                payload_preview = {
                    "provider": target_provider,
                    "entity_type": entity_type,
                    "status": "invalid",
                    "payload": {},
                    "issues": [{"code": "DESTINATION_MAPPING_INVALID", "message": str(exc)}],
                    "writes_performed": 0,
                    "execution_enabled": False,
                }

        conflicts: list[str] = []
        if not source_sample_complete:
            conflicts.append("SOURCE_SAMPLE_INCOMPLETE")
        if not target_sample_complete:
            conflicts.append("TARGET_SAMPLE_INCOMPLETE")
        if source_result is None or source_result.status != "ready":
            conflicts.append("SOURCE_MAPPING_NOT_READY")
        if target_result is None or target_result.status != "ready":
            conflicts.append("TARGET_MAPPING_NOT_READY")

        identity_status = str(candidate.get("identity_status") or "")
        if identity_status == "identity_candidate_requires_review":
            conflicts.append("UNIVERSAL_IDENTITY_REQUIRES_HUMAN_REVIEW")
        else:
            conflicts.append("UNIVERSAL_IDENTITY_NOT_UNIQUELY_RESOLVED")
        if target_version is None:
            conflicts.append("TARGET_PROVIDER_VERSION_UNAVAILABLE")
        if payload_preview is None or payload_preview.get("status") != "ready_for_review":
            conflicts.append("DESTINATION_PAYLOAD_NOT_READY")

        # A workspace-supplied schema and review-only identity candidate are
        # not sufficient to authorize a write. These gates stay explicit until
        # provider schemas are verified and an entity-specific writer is tested.
        conflicts.extend([
            "TARGET_SCHEMA_UNVERIFIED",
            "UNIVERSAL_EXECUTION_NOT_ENABLED",
        ])
        conflicts = sorted(set(conflicts))

        logical_key, idempotency_key = build_operation_keys(
            workspace_id=workspace_id,
            source_connection_id=source_connection_id,
            target_connection_id=target_connection_id,
            source_provider=source_provider,
            target_provider=target_provider,
            entity_type=entity_type,
            source_record_id=source_id,
            target_record_id=target_id,
            payload_hash=payload_hash,
            source_snapshot_hash=source_hash,
            target_snapshot_hash=target_hash,
            mapping_profile_hash=profile_hash,
        )
        items.append({
            "source_record_id": source_id or None,
            "source_label": candidate.get("source_label"),
            "target_record_id": target_id or None,
            "target_label": candidate.get("target_label"),
            "identity_status": identity_status,
            "matched_by": candidate.get("matched_by"),
            "source_mapping_status": source_result.status if source_result else None,
            "target_mapping_status": target_result.status if target_result else None,
            "source_snapshot_hash": source_hash,
            "target_snapshot_hash": target_hash,
            "target_provider_version": target_version,
            "payload_hash": payload_hash,
            "profile_hash": profile_hash,
            "logical_operation_key": logical_key,
            "idempotency_key": idempotency_key,
            "candidate_status": "review_required",
            "conflict_codes": conflicts,
            "requires_human_review": True,
            "payload_preview": payload_preview,
        })

    return {
        "status": "needs_review",
        "entity_type": entity_type,
        "identity_policy": plan["identity_policy"],
        "identity_fields": plan["identity_fields"],
        "source": plan["source"],
        "target": plan["target"],
        "summary": {
            **plan["summary"],
            "checked_candidates": len(items),
            "review_only_candidates": len(items),
            "conflicts": len(items),
            "execution_enabled": False,
            "writes_performed": 0,
        },
        "target_schema_hash": target_schema_hash,
        "mapping_profile_hash": profile_hash,
        "items": items,
        "mode": "universal_safety_check_only",
        "execution_enabled": False,
        "writes_performed": 0,
        "notice": (
            "Universal safety checks persisted snapshot and mapping fingerprints for review only. "
            "Every candidate remains blocked because cross-provider identity still requires human review, "
            "the supplied target schema is not provider-verified, and universal provider writes are not enabled."
        ),
    }