"""Deterministic multi-entity canonical mapping engine.

Only explicit, approved workspace rules transform provider fields. This
module does not guess field equivalence, join records, or perform writes.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field

from app.semantic_mapping.entity_catalog import (
    CanonicalEntity,
    CanonicalEntityRegistry,
    DEFAULT_ENTITY_REGISTRY,
)
from app.semantic_mapping.rules import MappingRule


class UniversalMappingIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    severity: str
    message: str
    source_path: str | None = None
    concept_id: str | None = None


class UniversalMappingResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str
    entity_type: str
    schema_version: str
    status: str
    canonical: dict[str, Any] | None = None
    applied_rule_ids: list[str] = Field(default_factory=list)
    issues: list[UniversalMappingIssue] = Field(default_factory=list)
    identity_candidates: list[str] = Field(default_factory=list)
    identity_policy: str = "explicit_review_only"
    writes_performed: int = 0
    execution_enabled: bool = False


class UniversalSemanticMappingEngine:
    """Maps any registered entity using exact paths and approved field rules."""

    def __init__(self, registry: CanonicalEntityRegistry = DEFAULT_ENTITY_REGISTRY) -> None:
        self.registry = registry

    @staticmethod
    def _source_value(record: dict[str, Any], path: str) -> Any:
        current: Any = record
        for part in path.split("."):
            if part.startswith("__") or part in {"", ".", ".."}:
                raise KeyError(path)
            if isinstance(current, dict) and part in current:
                current = current[part]
            elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
                current = current[int(part)]
            else:
                raise KeyError(path)
        return current

    @staticmethod
    def _set_path(payload: dict[str, Any], path: str, value: Any) -> None:
        parts = path.split(".")
        current = payload
        for part in parts[:-1]:
            if part.startswith("__") or part in {"", ".", ".."}:
                raise ValueError("canonical path contains an invalid segment")
            child = current.get(part)
            if child is None:
                current[part] = {}
            elif not isinstance(child, dict):
                raise ValueError(f"canonical path conflicts at '{part}'")
            current = current[part]
        leaf = parts[-1]
        if leaf.startswith("__") or leaf in {"", ".", ".."}:
            raise ValueError("canonical path contains an invalid final segment")
        if leaf in current and current[leaf] != value:
            raise ValueError("multiple source rules map conflicting values to one canonical field")
        current[leaf] = value

    @staticmethod
    def _transform(value: Any, rule: MappingRule) -> Any:
        transformed = value
        for operation in rule.transforms:
            if operation == "trim":
                if not isinstance(transformed, str):
                    raise ValueError("trim requires a text value")
                transformed = transformed.strip()
            elif operation == "normalize_whitespace":
                if not isinstance(transformed, str):
                    raise ValueError("normalize_whitespace requires a text value")
                transformed = " ".join(transformed.split())
            elif operation == "uppercase":
                if not isinstance(transformed, str):
                    raise ValueError("uppercase requires a text value")
                transformed = transformed.upper()
            elif operation == "lowercase":
                if not isinstance(transformed, str):
                    raise ValueError("lowercase requires a text value")
                transformed = transformed.lower()
            elif operation == "to_decimal":
                if isinstance(transformed, bool):
                    raise ValueError("boolean values cannot be converted to decimal")
                try:
                    transformed = Decimal(str(transformed).strip())
                except (InvalidOperation, ValueError, TypeError):
                    raise ValueError("value cannot be converted to decimal") from None
                if not transformed.is_finite():
                    raise ValueError("decimal values must be finite")
            elif operation == "to_integer":
                if isinstance(transformed, bool) or not re.fullmatch(r"[+-]?\d+", str(transformed).strip()):
                    raise ValueError("value cannot be converted to integer")
                transformed = int(str(transformed).strip())
        if rule.value_map is not None:
            key = str(transformed)
            if key not in rule.value_map:
                raise ValueError("value is not present in the approved value map")
            transformed = rule.value_map[key]
        return transformed

    @staticmethod
    def _validate_value(data_type: str, value: Any) -> Any:
        if value is None:
            return None
        if data_type in {"string", "email", "currency", "url"}:
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"expected a non-empty {data_type} string")
            cleaned = value.strip()
            if data_type == "email" and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", cleaned):
                raise ValueError("value is not a valid email address")
            if data_type == "currency" and not re.fullmatch(r"[A-Z]{3}", cleaned):
                raise ValueError("currency must be an uppercase three-letter ISO-style code")
            if data_type == "url":
                parsed = urlparse(cleaned)
                if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                    raise ValueError("URL must contain an http or https scheme and host")
            return cleaned
        if data_type == "decimal":
            if isinstance(value, bool):
                raise ValueError("boolean values cannot be used as decimal values")
            if isinstance(value, Decimal):
                result = value
            elif isinstance(value, (int, float)):
                result = Decimal(str(value))
            else:
                raise ValueError("expected a numeric value; add an explicit to_decimal transform for text")
            if not result.is_finite():
                raise ValueError("decimal values must be finite")
            return format(result, "f")
        if data_type == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError("expected an integer value")
            return value
        if data_type == "boolean":
            if not isinstance(value, bool):
                raise ValueError("expected a boolean value")
            return value
        if data_type == "date":
            if not isinstance(value, str):
                raise ValueError("date values must use an ISO-8601 text representation")
            try:
                return date.fromisoformat(value).isoformat()
            except ValueError:
                raise ValueError("date value is not valid ISO-8601") from None
        if data_type == "datetime":
            if not isinstance(value, str):
                raise ValueError("datetime values must use an ISO-8601 text representation")
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                raise ValueError("datetime value is not valid ISO-8601") from None
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError("datetime values must include a timezone offset")
            return parsed.isoformat()
        raise ValueError(f"unsupported canonical data type '{data_type}'")

    @staticmethod
    def _rule_value(rule: Any, field: str, alternate: str | None = None, default: Any = None) -> Any:
        if hasattr(rule, field):
            return getattr(rule, field)
        if alternate and hasattr(rule, alternate):
            return getattr(rule, alternate)
        return default

    def map_record(
        self,
        *,
        provider: str,
        entity_type: str,
        source_record: dict[str, Any],
        source_record_id: str | None = None,
        rules: Iterable[Any] = (),
    ) -> UniversalMappingResult:
        normalized_provider = provider.strip().lower()
        normalized_entity = entity_type.strip().lower()
        entity = self.registry.get(normalized_entity)
        if not isinstance(source_record, dict):
            raise ValueError("source_record must be a JSON object")
        serialized = json.dumps(source_record, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if len(serialized.encode("utf-8")) > 262_144:
            raise ValueError("source_record exceeds the 256 KiB preview limit")

        if normalized_entity == "product":
            payload: dict[str, Any] = {
                "entity_type": "product",
                "schema_version": entity.schema_version,
                "source": {"provider": normalized_provider, "record_id": source_record_id},
                "identifiers": {},
                "product": {},
                "inventory": {"on_hand": {}, "reserved": {}, "available": {}},
                "pricing": {"sales": {}, "cost": {}},
            }
        else:
            payload = {
                "entity_type": normalized_entity,
                "schema_version": entity.schema_version,
                "source": {"provider": normalized_provider, "record_id": source_record_id},
                "identifiers": {},
                "attributes": {},
            }

        by_concept = {field.concept_id: field for field in entity.fields}
        issues: list[UniversalMappingIssue] = []
        applied: list[str] = []
        seen_sources: set[str] = set()
        seen_targets: dict[str, Any] = {}
        rule_rows = list(rules)
        if len(rule_rows) > 500:
            raise ValueError("At most 500 mapping rules may be evaluated in one preview")

        for row in rule_rows:
            rule_id = str(self._rule_value(row, "rule_id", default=self._rule_value(row, "id", default="unknown")))
            rule_provider = str(self._rule_value(row, "provider", default="")).strip().lower()
            rule_entity = str(self._rule_value(row, "entity_type", default="product")).strip().lower()
            source_path = str(self._rule_value(row, "source_path", default="")).strip()
            concept_id = str(self._rule_value(row, "concept_id", default="")).strip()
            if rule_provider != normalized_provider or rule_entity != normalized_entity:
                continue

            if not source_path or source_path.startswith(".") or source_path.endswith(".") or ".." in source_path:
                issues.append(UniversalMappingIssue(
                    code="INVALID_SOURCE_PATH", severity="error",
                    message="Mapping rule contains an invalid source path.",
                    source_path=source_path or None, concept_id=concept_id or None,
                ))
                continue
            if source_path in seen_sources:
                issues.append(UniversalMappingIssue(
                    code="DUPLICATE_SOURCE_RULE", severity="error",
                    message="More than one active rule uses the same provider source path.",
                    source_path=source_path, concept_id=concept_id,
                ))
                continue
            seen_sources.add(source_path)

            field = by_concept.get(concept_id)
            if field is None:
                issues.append(UniversalMappingIssue(
                    code="UNKNOWN_OR_CROSS_ENTITY_CONCEPT", severity="error",
                    message="Rule references a concept outside this canonical entity contract.",
                    source_path=source_path, concept_id=concept_id,
                ))
                continue
            try:
                raw = self._source_value(source_record, source_path)
            except KeyError:
                # Provider payloads often expose alternative names across
                # endpoints/versions. An absent optional source path is not a
                # mapping failure and must not reserve its canonical target.
                continue
            if raw is None:
                issues.append(UniversalMappingIssue(
                    code="SOURCE_VALUE_NULL", severity="warning",
                    message="The configured source field is null in this record.",
                    source_path=source_path, concept_id=concept_id,
                ))
                continue

            rejected = bool(self._rule_value(row, "rejected", default=(
                self._rule_value(row, "approval_status", default="") == "rejected"
            )))
            approved = bool(self._rule_value(row, "approved", default=False))
            if rejected:
                issues.append(UniversalMappingIssue(
                    code="RULE_REJECTED", severity="error",
                    message="This mapping rule was rejected by a workspace administrator.",
                    source_path=source_path, concept_id=concept_id,
                ))
                continue
            if not approved:
                issues.append(UniversalMappingIssue(
                    code="RULE_PENDING_APPROVAL", severity="warning",
                    message="This mapping requires workspace administrator approval.",
                    source_path=source_path, concept_id=concept_id,
                ))
                continue

            try:
                transforms = self._rule_value(row, "transforms", "transforms_json", ()) or ()
                value_map = self._rule_value(row, "value_map", "value_map_json", None)
                normalized_rule = MappingRule(
                    rule_id=rule_id,
                    provider=normalized_provider,
                    entity_type=normalized_entity,
                    source_path=source_path,
                    concept_id=concept_id,
                    transforms=tuple(transforms),
                    value_map=value_map,
                    approved=True,
                )
                mapped = self._transform(raw, normalized_rule)
                mapped = self._validate_value(field.data_type, mapped)
                if field.target_path in seen_targets and seen_targets[field.target_path] != mapped:
                    issues.append(UniversalMappingIssue(
                        code="DUPLICATE_CANONICAL_TARGET", severity="error",
                        message="Different source values map to the same canonical field.",
                        source_path=source_path, concept_id=concept_id,
                    ))
                    continue
                seen_targets[field.target_path] = mapped
                self._set_path(payload, field.target_path, mapped)
                applied.append(rule_id)
            except (TypeError, ValueError, KeyError) as exc:
                issues.append(UniversalMappingIssue(
                    code="CANONICAL_VALUE_VALIDATION_FAILED", severity="error",
                    message=str(exc),
                    source_path=source_path, concept_id=concept_id,
                ))

        for field in entity.fields:
            if field.required:
                try:
                    value = self._source_value(payload, field.target_path)
                except KeyError:
                    value = None
                if value is None or value == "":
                    issues.append(UniversalMappingIssue(
                        code="REQUIRED_CANONICAL_FIELD_MISSING",
                        severity="warning",
                        message=f"Required canonical field '{field.name}' has not been populated.",
                        concept_id=field.concept_id,
                    ))

        has_errors = any(issue.severity == "error" for issue in issues)
        has_warnings = any(issue.severity == "warning" for issue in issues)
        status = "invalid" if has_errors else "needs_review" if has_warnings else "ready"
        return UniversalMappingResult(
            provider=normalized_provider,
            entity_type=normalized_entity,
            schema_version=entity.schema_version,
            status=status,
            canonical=payload,
            applied_rule_ids=applied,
            issues=issues,
            identity_candidates=list(entity.identity_candidates),
            identity_policy=entity.identity_policy,
            writes_performed=0,
            execution_enabled=False,
        )