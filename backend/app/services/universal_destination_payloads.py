"""Schema-validated, preview-only destination payload mapping for all canonical entities.

The target schema is supplied by a workspace operator and is treated as a
staging contract, not as proof that a provider accepts the payload. No writes
or provider API calls are performed here.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable
from urllib.parse import urlparse

from app.semantic_mapping.entity_catalog import DEFAULT_ENTITY_REGISTRY


_ALLOWED_TYPES = {"string", "email", "currency", "url", "decimal", "integer", "boolean", "date", "datetime"}
_ALLOWED_TRANSFORMS = {
    "trim", "normalize_whitespace", "uppercase", "lowercase", "to_decimal", "to_integer"
}
_PATH_RE = re.compile(r"^(?!.*(?:^|\.)__)[A-Za-z_][A-Za-z0-9_-]*(?:\.(?:[A-Za-z_][A-Za-z0-9_-]*|[0-9]{1,3}))*$")
_EMAIL_RE = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")


class UniversalDestinationPayloadError(ValueError):
    """Invalid canonical entity, target schema or destination mapping."""


def _get_path(value: dict[str, Any], path: str) -> Any:
    current: Any = value
    for part in path.split("."):
        if part.startswith("__") or part in {"", ".", ".."}:
            raise UniversalDestinationPayloadError("A field path contains an invalid segment.")
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return None
    return current


def _set_path(target: dict[str, Any], path: str, value: Any) -> None:
    if not _PATH_RE.fullmatch(path):
        raise UniversalDestinationPayloadError("A destination field path is invalid.")
    parts = path.split(".")
    current: Any = target
    for index, part in enumerate(parts[:-1]):
        next_part = parts[index + 1]
        if isinstance(current, dict):
            if part not in current:
                current[part] = [] if next_part.isdigit() else {}
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) <= 100:
            position = int(part)
            while len(current) <= position:
                current.append({})
            current = current[position]
        else:
            raise UniversalDestinationPayloadError("Destination field path conflicts with an existing value.")
    leaf = parts[-1]
    if isinstance(current, dict):
        if leaf in current and current[leaf] != value:
            raise UniversalDestinationPayloadError("Multiple mappings produce conflicting destination values.")
        current[leaf] = value
    elif isinstance(current, list) and leaf.isdigit() and int(leaf) <= 100:
        position = int(leaf)
        while len(current) <= position:
            current.append(None)
        current[position] = value
    else:
        raise UniversalDestinationPayloadError("Destination field path is invalid.")


def _apply_transforms(value: Any, rule: Any) -> Any:
    operations = list(getattr(rule, "transforms_json", None) or getattr(rule, "transforms", []) or [])
    for operation in operations:
        if operation not in _ALLOWED_TRANSFORMS:
            raise UniversalDestinationPayloadError(f"Unsupported transform: {operation}.")
        if operation in {"trim", "normalize_whitespace", "uppercase", "lowercase"}:
            if not isinstance(value, str):
                raise UniversalDestinationPayloadError(f"{operation} requires a text value.")
            if operation == "trim":
                value = value.strip()
            elif operation == "normalize_whitespace":
                value = " ".join(value.split())
            elif operation == "uppercase":
                value = value.upper()
            else:
                value = value.lower()
        elif operation == "to_decimal":
            if isinstance(value, bool):
                raise UniversalDestinationPayloadError("Boolean values cannot be converted to decimal.")
            try:
                value = Decimal(str(value).strip())
            except (InvalidOperation, ValueError, TypeError):
                raise UniversalDestinationPayloadError("Value cannot be converted to decimal.") from None
            if not value.is_finite():
                raise UniversalDestinationPayloadError("Decimal values must be finite.")
        elif operation == "to_integer":
            if isinstance(value, bool) or not re.fullmatch(r"[+-]?\d+", str(value).strip()):
                raise UniversalDestinationPayloadError("Value cannot be converted to integer.")
            value = int(str(value).strip())

    value_map = getattr(rule, "value_map_json", None)
    if value_map is None:
        value_map = getattr(rule, "value_map", None)
    if value_map is not None:
        key = str(value)
        if key not in value_map:
            raise UniversalDestinationPayloadError("Value is not present in the approved value map.")
        value = value_map[key]
    return value


def _validate_target_value(value: Any, expected: str, *, transformed: bool) -> Any:
    if expected not in _ALLOWED_TYPES:
        raise UniversalDestinationPayloadError(f"Unsupported target data type '{expected}'.")
    if value is None:
        raise UniversalDestinationPayloadError("Null values cannot populate destination fields.")
    if expected in {"string", "email", "currency", "url"}:
        if not isinstance(value, str) or not value.strip():
            raise UniversalDestinationPayloadError(f"Expected a non-empty {expected} string.")
        cleaned = value.strip()
        if expected == "email" and not _EMAIL_RE.fullmatch(cleaned):
            raise UniversalDestinationPayloadError("Value is not a valid email address.")
        if expected == "currency" and not re.fullmatch(r"[A-Z]{3}", cleaned):
            raise UniversalDestinationPayloadError("Currency must be an uppercase three-letter code.")
        if expected == "url":
            parsed = urlparse(cleaned)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise UniversalDestinationPayloadError("URL must use http or https and include a host.")
        return cleaned
    if expected == "decimal":
        if isinstance(value, bool) or (isinstance(value, str) and not transformed):
            raise UniversalDestinationPayloadError("Decimal text requires an explicit to_decimal transform.")
        try:
            number = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError):
            raise UniversalDestinationPayloadError("Value is not a decimal number.") from None
        if not number.is_finite():
            raise UniversalDestinationPayloadError("Decimal values must be finite.")
        return format(number, "f")
    if expected == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise UniversalDestinationPayloadError("Expected an integer value.")
        return value
    if expected == "boolean":
        if not isinstance(value, bool):
            raise UniversalDestinationPayloadError("Expected a boolean value.")
        return value
    if expected in {"date", "datetime"}:
        if not isinstance(value, str):
            raise UniversalDestinationPayloadError(f"{expected} values must be ISO-8601 strings.")
        from datetime import date, datetime
        try:
            if expected == "date":
                return date.fromisoformat(value).isoformat()
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError("timezone required")
            return parsed.isoformat()
        except ValueError:
            raise UniversalDestinationPayloadError(f"Value is not a valid timezone-aware ISO-8601 {expected}.") from None
    raise UniversalDestinationPayloadError(f"Unsupported target data type '{expected}'.")


def build_universal_destination_payload_preview(
    *,
    provider: str,
    entity_type: str,
    canonical: dict[str, Any],
    target_schema: dict[str, Any],
    rules: Iterable[Any],
) -> dict[str, Any]:
    """Apply approved exact-path rules to a bounded, caller-supplied target schema."""
    normalized_provider = provider.strip().lower()
    normalized_entity = entity_type.strip().lower()
    try:
        entity = DEFAULT_ENTITY_REGISTRY.get(normalized_entity)
    except KeyError as exc:
        raise UniversalDestinationPayloadError(str(exc)) from None
    if not isinstance(canonical, dict):
        raise UniversalDestinationPayloadError("Canonical record must be a JSON object.")
    if canonical.get("entity_type") != normalized_entity:
        raise UniversalDestinationPayloadError("Canonical record entity_type does not match the requested entity.")
    if canonical.get("schema_version") != entity.schema_version:
        raise UniversalDestinationPayloadError("Canonical record schema_version is not supported for this entity.")
    if target_schema.get("entity_type") not in {None, normalized_entity}:
        raise UniversalDestinationPayloadError("Target schema entity_type does not match the requested entity.")
    fields = target_schema.get("fields")
    required_fields = target_schema.get("required_fields") or []
    if not isinstance(fields, dict) or not fields or len(fields) > 500:
        raise UniversalDestinationPayloadError("Target schema must define between 1 and 500 fields.")
    if not isinstance(required_fields, list) or len(required_fields) > 500:
        raise UniversalDestinationPayloadError("Target schema required_fields must be a bounded list.")
    contract_id = str(target_schema.get("contract_id") or "").strip()
    contract_version = str(target_schema.get("version") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}", contract_id):
        raise UniversalDestinationPayloadError("Target schema contract_id is invalid.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+_-]{0,39}", contract_version):
        raise UniversalDestinationPayloadError("Target schema version is invalid.")

    normalized_fields: dict[str, dict[str, Any]] = {}
    for path, spec in fields.items():
        if not isinstance(path, str) or not _PATH_RE.fullmatch(path) or len(path) > 255:
            raise UniversalDestinationPayloadError("Target schema contains an invalid field path.")
        if not isinstance(spec, dict) or spec.get("type") not in _ALLOWED_TYPES:
            raise UniversalDestinationPayloadError(f"Target schema field '{path}' has an unsupported type.")
        normalized_fields[path] = {"type": spec["type"]}
    if len(set(required_fields)) != len(required_fields) or any(path not in normalized_fields for path in required_fields):
        raise UniversalDestinationPayloadError("Required target fields must be unique paths declared in fields.")
    for path, spec in normalized_fields.items():
        if bool(fields[path].get("required")) and path not in required_fields:
            raise UniversalDestinationPayloadError("Field-level required flags must also appear in required_fields.")

    allowed_source_paths = {field.target_path for field in entity.fields}
    payload: dict[str, Any] = {}
    issues: list[dict[str, str]] = []
    applied_rule_ids: list[str] = []
    seen_targets: set[str] = set()
    rule_rows = list(rules)
    if len(rule_rows) > 500:
        raise UniversalDestinationPayloadError("At most 500 destination rules may be evaluated per preview.")

    for rule in rule_rows:
        canonical_path = str(getattr(rule, "canonical_path", "")).strip()
        target_path = str(getattr(rule, "target_path", "")).strip()
        rule_id = str(getattr(rule, "id", "unknown"))
        if canonical_path not in allowed_source_paths:
            issues.append({"code": "CANONICAL_PATH_NOT_ALLOWED", "severity": "error", "target_path": target_path,
                           "message": "Rule does not reference a field in the selected canonical entity."})
            continue
        field_spec = normalized_fields.get(target_path)
        if field_spec is None:
            issues.append({"code": "DESTINATION_PATH_NOT_IN_SCHEMA", "severity": "error", "target_path": target_path,
                           "message": "Destination mapping path is not present in the supplied target schema."})
            continue
        if target_path in seen_targets:
            issues.append({"code": "DUPLICATE_DESTINATION_FIELD", "severity": "error", "target_path": target_path,
                           "message": "Multiple mapping rules target the same destination field."})
            continue
        seen_targets.add(target_path)
        approved = bool(getattr(rule, "approved", False))
        approval_status = str(getattr(rule, "approval_status", "approved" if approved else "pending"))
        if not approved or approval_status != "approved":
            issues.append({"code": "DESTINATION_RULE_NOT_APPROVED", "severity": "warning", "target_path": target_path,
                           "message": "Destination mapping requires explicit workspace administrator approval."})
            continue
        source_value = _get_path(canonical, canonical_path)
        if source_value is None:
            issues.append({"code": "CANONICAL_SOURCE_VALUE_MISSING", "severity": "warning", "target_path": target_path,
                           "message": "Canonical source value is empty; no destination value was generated."})
            continue
        try:
            operations = list(getattr(rule, "transforms_json", None) or getattr(rule, "transforms", []) or [])
            transformed = _apply_transforms(source_value, rule)
            final_value = _validate_target_value(
                transformed, field_spec["type"], transformed=("to_decimal" in operations)
            )
            _set_path(payload, target_path, final_value)
        except UniversalDestinationPayloadError as exc:
            issues.append({"code": "DESTINATION_MAPPING_INVALID", "severity": "error", "target_path": target_path,
                           "message": str(exc)})
            continue
        applied_rule_ids.append(rule_id)

    missing_required = []
    for required_path in required_fields:
        required_value = _get_path(payload, required_path)
        if required_value is None or (isinstance(required_value, str) and not required_value.strip()):
            missing_required.append(required_path)
            issues.append({"code": "REQUIRED_DESTINATION_FIELD_MISSING", "severity": "error",
                           "target_path": required_path,
                           "message": "Required target field has not been populated by an approved mapping."})
    if not applied_rule_ids:
        issues.append({"code": "NO_APPROVED_MAPPINGS", "severity": "warning", "target_path": "",
                       "message": "No approved destination mapping rules produced a field."})

    has_errors = any(issue["severity"] == "error" for issue in issues)
    has_warnings = any(issue["severity"] == "warning" for issue in issues)
    status = "needs_review" if has_errors or has_warnings else "ready_for_review"
    return {
        "provider": normalized_provider,
        "entity_type": normalized_entity,
        "canonical_schema_version": entity.schema_version,
        "target_contract_id": contract_id,
        "target_contract_version": contract_version,
        "target_schema_origin": "workspace_supplied_preview_schema_unverified",
        "payload_format": "synccore_universal_staging_contract_not_provider_api_request",
        "status": status,
        "payload": payload,
        "applied_rule_ids": applied_rule_ids,
        "missing_required_fields": missing_required,
        "issues": issues,
        "writes_performed": 0,
        "execution_enabled": False,
        "writable": False,
    }