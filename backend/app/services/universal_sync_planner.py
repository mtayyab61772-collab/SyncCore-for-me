"""Read-only cross-provider planning for non-Product canonical entities.

Only exact, shared canonical identity candidates are compared. Every candidate
is review-only; this module never authorizes or performs provider writes.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Iterable

from app.semantic_mapping.entity_catalog import DEFAULT_ENTITY_REGISTRY
from app.semantic_mapping.universal_engine import (
    UniversalMappingResult,
    UniversalSemanticMappingEngine,
)


IDENTITY_POLICY_VERSION = "universal-exact-candidate-review-v1"


def _value_at_path(payload: dict[str, Any], path: str) -> Any:
    current: Any = payload
    for segment in path.split("."):
        if not isinstance(current, dict) or segment not in current:
            return None
        current = current[segment]
    return current


def _record_id(record: dict[str, Any]) -> str | None:
    for key in (
        "external_id", "id", "Id", "name", "Product", "Material", "BusinessPartner",
        "SalesOrder", "PurchaseOrder", "DeliveryDocument", "BillingDocument",
        "PaymentDocument", "employee_number",
    ):
        value = record.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()[:255]
    return None


def _record_label(entity_type: str, canonical: dict[str, Any] | None) -> str | None:
    if not isinstance(canonical, dict):
        return None
    if entity_type == "product":
        value = _value_at_path(canonical, "product.name")
    elif entity_type == "contact":
        value = _value_at_path(canonical, "attributes.full_name")
        if not value:
            first = _value_at_path(canonical, "attributes.first_name")
            last = _value_at_path(canonical, "attributes.last_name")
            value = " ".join(str(part).strip() for part in (first, last) if part)
    else:
        preferred = {
            "company": "name",
            "customer": "display_name",
            "supplier": "name",
            "location": "name",
            "warehouse": "name",
            "sales_order": "order_number",
            "purchase_order": "order_number",
            "shipment": "shipment_number",
            "invoice": "invoice_number",
            "payment": "payment_reference",
            "employee": "employee_number",
        }.get(entity_type)
        value = _value_at_path(canonical, f"attributes.{preferred}") if preferred else None
    if value is None:
        return None
    return str(value).strip()[:160] or None


def _identity_fields(entity_type: str):
    entity = DEFAULT_ENTITY_REGISTRY.get(entity_type)
    # Product v1 deliberately preserves exact SKU as its only cross-provider
    # identity key. Provider-specific IDs are not portable identities.
    if entity_type == "product":
        fields = [field for field in entity.fields if field.name == "sku"]
    else:
        fields = [field for field in entity.fields if field.identity_candidate]
    return fields


def _identity_value(field_name: str, value: Any) -> str | None:
    if value is None or isinstance(value, (dict, list, bool)):
        return None
    candidate = str(value).strip()
    if not candidate:
        return None
    # Email addresses and DNS domains are case-insensitive identifiers.
    if field_name == "email" or field_name == "domain":
        candidate = candidate.casefold()
    return candidate


def _mapping_counts(items: list[tuple[dict[str, Any], UniversalMappingResult]]) -> dict[str, int]:
    counts = {"ready": 0, "needs_review": 0, "invalid": 0}
    for _, result in items:
        counts[result.status] += 1
    return counts


def build_universal_sync_plan(
    *,
    entity_type: str,
    source_provider: str,
    target_provider: str,
    source_records: list[dict[str, Any]],
    target_records: list[dict[str, Any]],
    source_rules: Iterable[Any],
    target_rules: Iterable[Any],
    source_sample_complete: bool,
    target_sample_complete: bool,
) -> dict[str, Any]:
    """Map bounded source/target samples and emit exact identity review candidates."""
    entity = DEFAULT_ENTITY_REGISTRY.get(entity_type)
    fields = _identity_fields(entity_type)
    source_rules = list(source_rules)
    target_rules = list(target_rules)
    mapper = UniversalSemanticMappingEngine()

    def map_records(provider: str, records: list[dict[str, Any]], rules: Iterable[Any]):
        mapped = []
        for record in records:
            identifier = _record_id(record)
            result = mapper.map_record(
                provider=provider,
                entity_type=entity_type,
                source_record=record,
                source_record_id=identifier,
                rules=rules,
            )
            mapped.append((record, result))
        return mapped

    source_mapped = map_records(source_provider, source_records, list(source_rules))
    target_mapped = map_records(target_provider, target_records, list(target_rules))

    source_occurrences: dict[tuple[str, str], int] = Counter()
    target_index: dict[tuple[str, str], list[tuple[dict[str, Any], UniversalMappingResult]]] = defaultdict(list)

    def candidate_keys(result: UniversalMappingResult):
        if result.status == "invalid" or not isinstance(result.canonical, dict):
            return []
        keys = []
        for field in fields:
            raw = _value_at_path(result.canonical, field.target_path)
            value = _identity_value(field.name, raw)
            if value is not None:
                keys.append((field.target_path, value))
        return keys

    for _, result in source_mapped:
        source_occurrences.update(candidate_keys(result))
    for record, result in target_mapped:
        for key in candidate_keys(result):
            target_index[key].append((record, result))

    items: list[dict[str, Any]] = []
    matched_candidates = 0
    needs_review = 0

    for source_record, source_result in source_mapped:
        source_id = _record_id(source_record)
        source_label = _record_label(entity_type, source_result.canonical)
        identity_status = "no_exact_identity_candidate"
        target_match = None
        matched_paths: list[str] = []

        if source_result.status == "invalid":
            identity_status = "source_mapping_invalid"
        else:
            keys = candidate_keys(source_result)
            if not keys:
                identity_status = "identity_candidate_missing"
            else:
                possible_matches = []
                duplicate_source = False
                duplicate_target = False
                for key in keys:
                    targets = target_index.get(key, [])
                    if not targets:
                        continue
                    if source_occurrences[key] > 1:
                        duplicate_source = True
                        continue
                    if len(targets) > 1:
                        duplicate_target = True
                        continue
                    possible_matches.append((key[0], targets[0]))
                distinct_target_ids = {
                    _record_id(match[1][0]) or f"row:{id(match[1][0])}"
                    for match in possible_matches
                }
                if duplicate_source:
                    identity_status = "duplicate_source_identity_candidate"
                elif duplicate_target:
                    identity_status = "duplicate_target_identity_candidate"
                elif len(distinct_target_ids) > 1:
                    identity_status = "conflicting_identity_candidates"
                elif possible_matches:
                    target_ids = {
                        _record_id(match[1][0]) or f"row:{id(match[1][0])}"
                        for match in possible_matches
                    }
                    target_match = possible_matches[0][1]
                    matched_paths = sorted({match[0] for match in possible_matches})
                    if not source_sample_complete:
                        identity_status = "source_sample_incomplete_match_candidate"
                    elif not target_sample_complete:
                        identity_status = "target_sample_incomplete_match_candidate"
                    else:
                        identity_status = "identity_candidate_requires_review"
                    matched_candidates += 1
                elif duplicate_source:
                    identity_status = "duplicate_source_identity_candidate"

        target_record = target_match[0] if target_match else None
        target_result = target_match[1] if target_match else None
        issue_codes = [issue.code for issue in source_result.issues]
        if target_result is not None:
            issue_codes.extend(issue.code for issue in target_result.issues)

        # Universal identity policies are intentionally review-only. Even a
        # unique exact candidate can never make a plan executable or write-ready.
        item_needs_review = True
        needs_review += 1
        items.append({
            "source_record_id": source_id,
            "source_label": source_label,
            "target_record_id": _record_id(target_record) if target_record else None,
            "target_label": _record_label(entity_type, target_result.canonical) if target_result else None,
            "identity_status": identity_status,
            "matched_by": matched_paths or None,
            "source_mapping_status": source_result.status,
            "target_mapping_status": target_result.status if target_result else None,
            "issue_codes": sorted(set(issue_codes)),
            "requires_human_review": item_needs_review,
        })

    source_counts = _mapping_counts(source_mapped)
    target_counts = _mapping_counts(target_mapped)
    return {
        "status": "needs_review",
        "entity_type": entity_type,
        "identity_policy": IDENTITY_POLICY_VERSION,
        "identity_fields": [field.target_path for field in fields],
        "source": {
            "provider": source_provider,
            "records_read": len(source_records),
            "sample_complete": source_sample_complete,
            "mapping": source_counts,
            "rule_ids": sorted({
                str(getattr(rule, "rule_id", getattr(rule, "id", "unknown")))
                for rule in list(source_rules)
            }),
        },
        "target": {
            "provider": target_provider,
            "records_read": len(target_records),
            "sample_complete": target_sample_complete,
            "mapping": target_counts,
            "rule_ids": sorted({
                str(getattr(rule, "rule_id", getattr(rule, "id", "unknown")))
                for rule in list(target_rules)
            }),
        },
        "summary": {
            "source_records": len(source_records),
            "target_records": len(target_records),
            "source_ready_records": source_counts["ready"],
            "target_ready_records": target_counts["ready"],
            "identity_candidates_matched": matched_candidates,
            "records_needing_review": needs_review,
            "source_sample_complete": source_sample_complete,
            "target_sample_complete": target_sample_complete,
        },
        "items": items,
        "mode": "preview_only",
        "writes_performed": 0,
        "execution_enabled": False,
        "notice": (
            "Universal identity candidates are exact comparisons of the same canonical field only. "
            "Every candidate requires human review; names and provider-specific IDs are not used "
            "as cross-provider identity. This plan is non-executable and performed no writes."
        ),
    }