"""Build deterministic, non-executable destination payload previews.

These are SyncCore staging contracts, not provider API request bodies. A
workspace must explicitly configure and approve every canonical-to-target rule.
"""
from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

CANONICAL_PATHS = {
    "product.name",
    "product.description",
    "product.sku",
    "identifiers.netsuite_item_id",
    "inventory.on_hand.value",
    "inventory.on_hand.unit",
    "inventory.on_hand.location_id",
    "inventory.reserved.value",
    "inventory.available.value",
    "pricing.sales.amount",
    "pricing.sales.currency",
    "pricing.cost.amount",
    "pricing.cost.currency",
}

DESTINATION_CONTRACTS: dict[str, dict[str, Any]] = {
    "shopify": {
        "contract_id": "synccore.shopify.product-staging.v1",
        "version": "1.0.0",
        "fields": {
            "title": {"type": "string", "required": True},
            "vendor": {"type": "string", "required": False},
            "descriptionHtml": {"type": "string", "required": False},
            "variants.0.sku": {"type": "string", "required": False},
        },
        "required_fields": ["title"],
        "contract_notice": (
            "Shopify product staging fields only. This is not an authenticated or "
            "verified Shopify GraphQL request, and Shopify writes remain disabled "
            "until provider schema, tenant and concurrency qualification pass."
        ),
        "execution_enabled": False,
    },
    "woocommerce": {
        "contract_id": "synccore.woocommerce.product-staging.v1",
        "version": "1.0.0",
        "fields": {
            "name": {"type": "string", "required": True},
            "description": {"type": "string", "required": False},
            "sku": {"type": "string", "required": True},
            "regular_price": {"type": "decimal", "required": False},
            "sale_price": {"type": "decimal", "required": False},
        },
        "required_fields": ["name", "sku"],
        "contract_notice": (
            "WooCommerce-compatible staging fields only. This is not an authenticated or "
            "verified WooCommerce API request, and the WooCommerce write adapter remains disabled."
        ),
        "execution_enabled": False,
    },
}

_TRANSFORMS = {
    "trim", "normalize_whitespace", "uppercase", "lowercase",
    "to_decimal", "to_integer",
}
_DECIMAL_FIELDS = {"decimal"}


class DestinationPayloadError(ValueError):
    """Invalid destination field profile or payload construction input."""


def _get_path(value: dict[str, Any], path: str) -> Any:
    current: Any = value
    for segment in path.split("."):
        if isinstance(current, dict) and segment in current:
            current = current[segment]
        elif isinstance(current, list) and segment.isdigit() and int(segment) < len(current):
            current = current[int(segment)]
        else:
            return None
    return current


def _set_path(target: dict[str, Any], path: str, value: Any) -> None:
    segments = path.split(".")
    current: Any = target
    for index, segment in enumerate(segments[:-1]):
        next_is_list = segments[index + 1].isdigit()
        if isinstance(current, dict):
            if segment not in current:
                current[segment] = [] if segment.isdigit() else ([] if next_is_list else {})
            current = current[segment]
        elif isinstance(current, list) and segment.isdigit():
            position = int(segment)
            while len(current) <= position:
                current.append({})
            current = current[position]
        else:
            raise DestinationPayloadError("Destination field path conflicts with an existing value.")
    leaf = segments[-1]
    if isinstance(current, dict):
        if leaf in current and current[leaf] != value:
            raise DestinationPayloadError("Multiple rules target the same field with different values.")
        current[leaf] = value
    elif isinstance(current, list) and leaf.isdigit():
        position = int(leaf)
        while len(current) <= position:
            current.append(None)
        current[position] = value
    else:
        raise DestinationPayloadError("Destination field path is invalid.")


def _transform(value: Any, rule: Any) -> Any:
    transformed = value
    for operation in list(getattr(rule, "transforms_json", None) or getattr(rule, "transforms", []) or []):
        if operation not in _TRANSFORMS:
            raise DestinationPayloadError(f"Unsupported transformation: {operation}.")
        if operation in {"trim", "normalize_whitespace", "uppercase", "lowercase"}:
            if not isinstance(transformed, str):
                raise DestinationPayloadError(f"{operation} requires a text value.")
            if operation == "trim":
                transformed = transformed.strip()
            elif operation == "normalize_whitespace":
                transformed = " ".join(transformed.split())
            elif operation == "uppercase":
                transformed = transformed.upper()
            else:
                transformed = transformed.lower()
        elif operation == "to_decimal":
            try:
                transformed = Decimal(str(transformed).strip())
            except (InvalidOperation, ValueError):
                raise DestinationPayloadError("Value cannot be converted to a decimal.") from None
            if not transformed.is_finite():
                raise DestinationPayloadError("Decimal value must be finite.")
        elif operation == "to_integer":
            if isinstance(transformed, bool) or not re.fullmatch(r"[+-]?\d+", str(transformed).strip()):
                raise DestinationPayloadError("Value cannot be converted to an integer.")
            transformed = int(str(transformed).strip())

    value_map = getattr(rule, "value_map_json", None)
    if value_map is None:
        value_map = getattr(rule, "value_map", None)
    if value_map is not None:
        key = str(transformed)
        if key not in value_map:
            raise DestinationPayloadError("Value is not present in the configured destination value map.")
        transformed = value_map[key]
    return transformed


def _json_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    return value


def _is_type(value: Any, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str) and bool(value.strip())
    if expected == "decimal":
        if isinstance(value, bool):
            return False
        try:
            return Decimal(str(value)).is_finite()
        except (InvalidOperation, ValueError):
            return False
    return False


def build_destination_payload_preview(
    *,
    provider: str,
    canonical: dict[str, Any],
    rules: Iterable[Any],
) -> dict[str, Any]:
    """Apply approved explicit mappings to a strict, provider-specific preview contract."""
    normalized_provider = provider.strip().lower()
    contract = DESTINATION_CONTRACTS.get(normalized_provider)
    if contract is None:
        raise DestinationPayloadError("Destination payload preview is not supported for this provider.")

    payload: dict[str, Any] = {}
    issues: list[dict[str, str]] = []
    applied_rule_ids: list[str] = []
    seen_targets: set[str] = set()

    for rule in list(rules):
        canonical_path = str(getattr(rule, "canonical_path", "")).strip()
        target_path = str(getattr(rule, "target_path", "")).strip()
        rule_id = str(getattr(rule, "id", ""))
        if canonical_path not in CANONICAL_PATHS:
            issues.append({
                "code": "CANONICAL_PATH_NOT_ALLOWED",
                "severity": "error",
                "target_path": target_path,
                "message": "Rule references a canonical field outside Product v1.",
            })
            continue
        field_spec = contract["fields"].get(target_path)
        if field_spec is None:
            issues.append({
                "code": "DESTINATION_PATH_NOT_ALLOWED",
                "severity": "error",
                "target_path": target_path,
                "message": "Target field is not supported by this destination preview contract.",
            })
            continue
        if target_path in seen_targets:
            issues.append({
                "code": "DUPLICATE_DESTINATION_FIELD",
                "severity": "error",
                "target_path": target_path,
                "message": "More than one destination mapping rule targets this field.",
            })
            continue
        seen_targets.add(target_path)

        approved = bool(getattr(rule, "approved", False))
        approval_status = str(getattr(rule, "approval_status", "approved" if approved else "pending"))
        if not approved or approval_status != "approved":
            issues.append({
                "code": "DESTINATION_RULE_NOT_APPROVED",
                "severity": "warning",
                "target_path": target_path,
                "message": "Destination field mapping requires explicit workspace administrator approval.",
            })
            continue

        source_value = _get_path(canonical, canonical_path)
        if source_value is None:
            issues.append({
                "code": "CANONICAL_SOURCE_VALUE_MISSING",
                "severity": "warning",
                "target_path": target_path,
                "message": "The canonical source field is empty; no destination value was generated.",
            })
            continue

        try:
            transformed = _transform(source_value, rule)
        except DestinationPayloadError as exc:
            issues.append({
                "code": "DESTINATION_TRANSFORMATION_FAILED",
                "severity": "error",
                "target_path": target_path,
                "message": str(exc),
            })
            continue

        if not _is_type(transformed, field_spec["type"]):
            issues.append({
                "code": "DESTINATION_TYPE_VALIDATION_FAILED",
                "severity": "error",
                "target_path": target_path,
                "message": f"Destination field requires a non-empty {field_spec['type']} value.",
            })
            continue
        try:
            _set_path(payload, target_path, transformed)
        except DestinationPayloadError as exc:
            issues.append({
                "code": "DESTINATION_FIELD_CONFLICT",
                "severity": "error",
                "target_path": target_path,
                "message": str(exc),
            })
            continue
        applied_rule_ids.append(rule_id)

    missing_required = []
    for required_path in contract["required_fields"]:
        value = _get_path(payload, required_path)
        if value is None or (isinstance(value, str) and not value.strip()):
            missing_required.append(required_path)
            issues.append({
                "code": "REQUIRED_DESTINATION_FIELD_MISSING",
                "severity": "error",
                "target_path": required_path,
                "message": "Required destination field has not been populated by an approved mapping.",
            })

    has_errors = any(issue["severity"] == "error" for issue in issues)
    status = "needs_review" if has_errors or any(issue["severity"] == "warning" for issue in issues) else "ready_for_review"
    payload_json = _json_value(payload)
    return {
        "provider": normalized_provider,
        "contract_id": contract["contract_id"],
        "contract_version": contract["version"],
        "payload_format": "synccore_staging_contract_not_provider_api_request",
        "status": status,
        "payload": payload_json,
        "applied_rule_ids": applied_rule_ids,
        "missing_required_fields": missing_required,
        "issues": issues,
        "writes_performed": 0,
        "execution_enabled": False,
        "writable": False,
        "contract_notice": contract.get("contract_notice"),
    }


def hash_payload_preview(preview: dict[str, Any]) -> str:
    serialized = json.dumps(preview, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()
