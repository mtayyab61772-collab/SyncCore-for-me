"""Deterministic, read-only product synchronization planning.

This module deliberately separates planning from execution. It creates no
provider writes and never infers identity from names or provider-specific IDs.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Iterable

from app.semantic_mapping.engine import MappingIssue, MappingResult, SemanticMappingEngine
from app.semantic_mapping.rules import MappingRule, get_default_product_rules


IDENTITY_POLICY_VERSION = "exact-canonical-sku-v1"


def build_workspace_mapping_rules(
    provider: str,
    persisted_rules: Iterable[Any],
) -> list[MappingRule]:
    """Use workspace-persisted rules when present, otherwise curated defaults.

    Custom workspace rules always take precedence as a complete ruleset. The
    mapper itself applies only approved rules; pending/rejected rules remain
    visible as review issues.
    """
    rows = list(persisted_rules)
    if not rows:
        return list(get_default_product_rules(provider))
    mapped_rules = [
        MappingRule(
            rule_id=str(row.id),
            provider=row.provider,
            entity_type=row.entity_type,
            source_path=row.source_path,
            concept_id=row.concept_id,
            transforms=tuple(row.transforms_json or []),
            value_map=row.value_map_json,
            approved=bool(row.approved),
            rejected=row.approval_status == "rejected",
            version=str(row.version),
            description=row.description or "",
        )
        for row in rows
    ]
    # Persisted profiles created before the single-variant SKU projection may
    # not contain this curated connector DTO rule. Add it only when the workspace
    # has not explicitly created a product.sku rule of its own.
    if provider.strip().lower() == "shopify" and not any(
        rule.concept_id == "product.sku" for rule in mapped_rules
    ):
        mapped_rules.extend(
            rule for rule in get_default_product_rules(provider)
            if rule.rule_id == "shopify-connector-single-variant-sku-v1"
        )
    return mapped_rules


def _record_id(record: dict[str, Any]) -> str | None:
    for key in ("external_id", "Product", "Material", "id"):
        value = record.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def _prepare_product_record(provider: str, record: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Project only unambiguous source fields into the current Product v1 model."""
    prepared = dict(record)
    multi_variant = False
    if provider.strip().lower() == "shopify":
        variants = record.get("variants") or []
        if isinstance(variants, list) and len(variants) == 1 and isinstance(variants[0], dict):
            # Product v1 holds one SKU. Never collapse a multi-variant product to
            # the first variant because that would lose product identity.
            prepared["sku"] = variants[0].get("sku")
            prepared["SKU"] = variants[0].get("sku")
        elif isinstance(variants, list) and len(variants) > 1:
            multi_variant = True
            prepared.pop("sku", None)
            prepared.pop("SKU", None)
    return prepared, multi_variant


def map_product_records(
    provider: str,
    records: list[dict[str, Any]],
    rules: list[MappingRule],
) -> list[tuple[dict[str, Any], MappingResult, str | None]]:
    """Map provider DTOs into canonical Product v1 with safe Shopify projection."""
    engine = SemanticMappingEngine()
    mapped: list[tuple[dict[str, Any], MappingResult, str | None]] = []
    for record in records:
        prepared, multi_variant = _prepare_product_record(provider, record)
        identifier = _record_id(record)
        result = engine.map_record(
            provider=provider,
            source_record=prepared,
            source_record_id=identifier,
            rules=rules,
        )
        if multi_variant:
            result.issues.append(MappingIssue(
                code="MULTI_VARIANT_PRODUCT_NOT_SUPPORTED_IN_PRODUCT_V1",
                severity="warning",
                source_path="variants",
                message="Product v1 represents one SKU. This multi-variant Shopify product requires a variant-aware canonical contract.",
            ))
            result.status = "needs_review"
        sku = None
        if result.status != "invalid" and result.canonical is not None:
            sku_value = result.canonical.product.sku
            if sku_value is not None:
                sku = str(sku_value).strip() or None
        mapped.append((record, result, sku))
    return mapped


def _mapping_counts(mapped: list[tuple[dict[str, Any], MappingResult, str | None]]) -> dict[str, int]:
    counts = {"ready": 0, "needs_review": 0, "invalid": 0}
    for _, result, _ in mapped:
        counts[result.status] += 1
    return counts


def build_product_sync_plan(
    *,
    source_provider: str,
    target_provider: str,
    source_records: list[dict[str, Any]],
    target_records: list[dict[str, Any]],
    source_rules: list[MappingRule],
    target_rules: list[MappingRule],
    source_sample_complete: bool,
    target_sample_complete: bool,
) -> dict[str, Any]:
    """Map both samples to canonical Product v1 and match only exact SKUs."""
    source_mapped = map_product_records(source_provider, source_records, source_rules)
    target_mapped = map_product_records(target_provider, target_records, target_rules)

    source_sku_counts = Counter(sku for _, result, sku in source_mapped if result.status != "invalid" and sku)
    target_sku_counts = Counter(sku for _, result, sku in target_mapped if result.status != "invalid" and sku)

    target_by_sku: dict[str, list[tuple[dict[str, Any], MappingResult, str | None]]] = defaultdict(list)
    for item in target_mapped:
        record, result, sku = item
        if result.status != "invalid" and sku:
            target_by_sku[sku].append(item)

    items: list[dict[str, Any]] = []
    exact_matches = 0
    needs_review = 0

    for source_record, source_result, sku in source_mapped:
        source_id = _record_id(source_record)
        source_label = (
            source_result.canonical.product.name
            if source_result.canonical is not None else None
        )
        target_match: tuple[dict[str, Any], MappingResult, str | None] | None = None
        identity_status: str

        if source_result.status == "invalid":
            identity_status = "source_mapping_invalid"
        elif not sku:
            identity_status = "source_sku_missing"
        elif source_sku_counts[sku] > 1:
            identity_status = "duplicate_source_sku"
        elif target_sku_counts[sku] > 1:
            identity_status = "duplicate_target_sku"
        elif not source_sample_complete:
            if target_by_sku.get(sku):
                target_match = target_by_sku[sku][0]
            identity_status = "source_sample_incomplete"
        elif not target_sample_complete:
            if target_by_sku.get(sku):
                target_match = target_by_sku[sku][0]
                identity_status = "target_sample_incomplete_match_candidate"
            else:
                identity_status = "target_sample_incomplete"
        elif target_by_sku.get(sku):
            target_match = target_by_sku[sku][0]
            identity_status = "matched_exact_sku"
            exact_matches += 1
        else:
            identity_status = "no_exact_target_match"

        target_id = _record_id(target_match[0]) if target_match else None
        target_label = (
            target_match[1].canonical.product.name
            if target_match and target_match[1].canonical is not None else None
        )
        issue_codes = [issue.code for issue in source_result.issues]
        if target_match:
            issue_codes.extend(issue.code for issue in target_match[1].issues)

        item_needs_review = (
            identity_status != "matched_exact_sku"
            or source_result.status != "ready"
            or (target_match is not None and target_match[1].status != "ready")
        )
        if item_needs_review:
            needs_review += 1

        items.append({
            "source_record_id": source_id,
            "source_label": source_label,
            "target_record_id": target_id,
            "target_label": target_label,
            "identity_status": identity_status,
            "matched_by": "canonical.product.sku" if target_match else None,
            "source_mapping_status": source_result.status,
            "target_mapping_status": target_match[1].status if target_match else None,
            "issue_codes": sorted(set(issue_codes)),
            "requires_human_review": item_needs_review,
        })

    source_counts = _mapping_counts(source_mapped)
    target_counts = _mapping_counts(target_mapped)
    all_source_items_exactly_matched = bool(items) and all(
        item["identity_status"] == "matched_exact_sku" for item in items
    )
    all_mappings_ready = (
        source_counts["ready"] == len(source_mapped)
        and target_counts["ready"] == len(target_mapped)
    )
    status = (
        "plan_ready"
        if all_source_items_exactly_matched
        and all_mappings_ready
        and source_sample_complete
        and target_sample_complete
        else "needs_review"
    )

    return {
        "status": status,
        "identity_policy": IDENTITY_POLICY_VERSION,
        "source": {
            "provider": source_provider,
            "records_read": len(source_records),
            "sample_complete": source_sample_complete,
            "mapping": source_counts,
            "rule_ids": [rule.rule_id for rule in source_rules],
        },
        "target": {
            "provider": target_provider,
            "records_read": len(target_records),
            "sample_complete": target_sample_complete,
            "mapping": target_counts,
            "rule_ids": [rule.rule_id for rule in target_rules],
        },
        "summary": {
            "source_records": len(source_records),
            "target_records": len(target_records),
            "source_ready_records": source_counts["ready"],
            "target_ready_records": target_counts["ready"],
            "exact_sku_matches": exact_matches,
            "records_needing_review": needs_review,
            "source_sample_complete": source_sample_complete,
            "target_sample_complete": target_sample_complete,
        },
        "items": items,
        "mode": "preview_only",
        "writes_performed": 0,
        "execution_enabled": False,
        "notice": (
            "Preview plan only. Exact canonical SKU is the sole identity strategy. "
            "Names and provider-specific IDs are never used as automatic matches. "
            "No source or destination records were created, updated or deleted."
        ),
    }