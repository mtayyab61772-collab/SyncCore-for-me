"""Deterministic semantic mapping, transformation and validation engine."""

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.semantic_mapping.catalog import DEFAULT_CONCEPT_REGISTRY, SemanticConceptRegistry
from app.semantic_mapping.rules import MappingRule, get_default_product_rules
from app.semantic_mapping.schemas import CanonicalProduct


class MappingIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    severity: Literal["warning", "error"]
    message: str
    source_path: str | None = None
    concept_id: str | None = None


class MappingResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str
    entity_type: Literal["product"] = "product"
    status: Literal["ready", "needs_review", "invalid"]
    canonical: CanonicalProduct | None = None
    applied_rule_ids: list[str] = Field(default_factory=list)
    issues: list[MappingIssue] = Field(default_factory=list)


class SemanticMappingEngine:
    """Applies exact approved rules; it never infers semantic equivalence."""

    def __init__(
        self,
        registry: SemanticConceptRegistry = DEFAULT_CONCEPT_REGISTRY,
    ) -> None:
        self.registry = registry

    @staticmethod
    def _get_source_value(record: dict[str, Any], path: str) -> Any:
        current: Any = record
        for segment in path.split("."):
            if isinstance(current, dict) and segment in current:
                current = current[segment]
                continue
            if isinstance(current, list) and segment.isdigit():
                index = int(segment)
                if index < len(current):
                    current = current[index]
                    continue
            raise KeyError(path)
        return current

    @staticmethod
    def _set_target_value(payload: dict[str, Any], path: str, value: Any) -> None:
        segments = path.split(".")
        current = payload
        for segment in segments[:-1]:
            existing = current.get(segment)
            if existing is None:
                current[segment] = {}
            elif not isinstance(existing, dict):
                raise ValueError(f"Canonical target path conflicts at: {segment}")
            current = current[segment]
        leaf = segments[-1]
        if leaf in current and current[leaf] != value:
            raise ValueError(f"Conflicting source values target the same concept: {path}")
        current[leaf] = value

    @staticmethod
    def _transform(value: Any, rule: MappingRule) -> Any:
        transformed = value
        for operation in rule.transforms:
            if operation == "trim":
                if not isinstance(transformed, str):
                    raise ValueError("trim requires a string value")
                transformed = transformed.strip()
            elif operation == "normalize_whitespace":
                if not isinstance(transformed, str):
                    raise ValueError("normalize_whitespace requires a string value")
                transformed = " ".join(transformed.split())
            elif operation == "uppercase":
                if not isinstance(transformed, str):
                    raise ValueError("uppercase requires a string value")
                transformed = transformed.upper()
            elif operation == "lowercase":
                if not isinstance(transformed, str):
                    raise ValueError("lowercase requires a string value")
                transformed = transformed.lower()
            elif operation == "to_decimal":
                try:
                    transformed = Decimal(str(transformed).strip())
                except (InvalidOperation, ValueError):
                    raise ValueError("value cannot be converted to a decimal") from None
                if not transformed.is_finite():
                    raise ValueError("decimal value must be finite")
            elif operation == "to_integer":
                try:
                    if isinstance(transformed, bool):
                        raise ValueError
                    text = str(transformed).strip()
                    if not re.fullmatch(r"[+-]?\d+", text):
                        raise ValueError
                    transformed = int(text)
                except (ValueError, TypeError):
                    raise ValueError("value cannot be converted to an integer") from None

        if rule.value_map is not None:
            key = str(transformed)
            if key not in rule.value_map:
                raise ValueError(f"value {key!r} is not present in the configured value map")
            transformed = rule.value_map[key]
        return transformed

    @staticmethod
    def _validate_concept_value(data_type: str, value: Any) -> Any:
        if value is None:
            return None
        if data_type == "string":
            if not isinstance(value, str):
                raise ValueError("expected a string; add an explicit conversion rule if appropriate")
            return value
        if data_type == "decimal":
            if isinstance(value, bool):
                raise ValueError("boolean values cannot be used as decimal quantities")
            if isinstance(value, Decimal):
                result = value
            elif isinstance(value, int):
                result = Decimal(value)
            elif isinstance(value, float):
                result = Decimal(str(value))
            else:
                raise ValueError(
                    "expected a numeric value; strings require an explicit to_decimal transformation"
                )
            if not result.is_finite():
                raise ValueError("decimal value must be finite")
            return result
        if data_type == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError("expected an integer value")
            return value
        if data_type == "boolean":
            if not isinstance(value, bool):
                raise ValueError("expected a boolean value")
            return value
        raise ValueError(f"unsupported semantic data type: {data_type}")

    def map_record(
        self,
        *,
        provider: str,
        source_record: dict[str, Any],
        source_record_id: str | None = None,
        rules: tuple[MappingRule, ...] | list[MappingRule] | None = None,
    ) -> MappingResult:
        normalized_provider = provider.strip().lower()
        active_rules = (
            tuple(rules) if rules is not None
            else get_default_product_rules(normalized_provider)
        )
        issues: list[MappingIssue] = []
        applied_rule_ids: list[str] = []
        seen_source_paths: set[str] = set()

        payload: dict[str, Any] = {
            "entity_type": "product",
            "schema_version": "1.0.0",
            "source": {"provider": normalized_provider, "record_id": source_record_id},
            "identifiers": {},
            "product": {},
            "inventory": {"on_hand": {}, "reserved": {}, "available": {}},
            "pricing": {"sales": {}, "cost": {}},
        }

        for rule in active_rules:
            if rule.provider != normalized_provider or rule.entity_type != "product":
                continue
            if rule.source_path in seen_source_paths:
                issues.append(MappingIssue(
                    code="DUPLICATE_SOURCE_RULE", severity="error",
                    source_path=rule.source_path, concept_id=rule.concept_id,
                    message="More than one active rule uses the same provider source path.",
                ))
                continue
            seen_source_paths.add(rule.source_path)

            try:
                concept = self.registry.get(rule.concept_id)
            except KeyError:
                issues.append(MappingIssue(
                    code="UNKNOWN_CONCEPT", severity="error",
                    source_path=rule.source_path, concept_id=rule.concept_id,
                    message=f"Rule references an unknown concept: {rule.concept_id}.",
                ))
                continue

            try:
                raw_value = self._get_source_value(source_record, rule.source_path)
            except KeyError:
                continue

            if raw_value is None:
                issues.append(MappingIssue(
                    code="EMPTY_SOURCE_VALUE", severity="warning",
                    source_path=rule.source_path, concept_id=rule.concept_id,
                    message="Source field exists but contains no value.",
                ))
                continue

            if rule.rejected:
                issues.append(MappingIssue(
                    code="RULE_REJECTED", severity="error",
                    source_path=rule.source_path, concept_id=rule.concept_id,
                    message=rule.description or "This mapping was rejected by a workspace administrator.",
                ))
                continue

            if not rule.approved:
                issues.append(MappingIssue(
                    code="RULE_PENDING_APPROVAL", severity="warning",
                    source_path=rule.source_path, concept_id=rule.concept_id,
                    message=rule.description or "This mapping requires administrator approval.",
                ))
                continue

            try:
                value = self._transform(raw_value, rule)
                value = self._validate_concept_value(concept.data_type, value)
                if value is None:
                    raise ValueError("transformation produced an empty value")
                self._set_target_value(payload, concept.target_path, value)
                applied_rule_ids.append(rule.rule_id)
            except (ValueError, TypeError) as exc:
                issues.append(MappingIssue(
                    code="TRANSFORMATION_OR_VALIDATION_FAILED", severity="error",
                    source_path=rule.source_path, concept_id=rule.concept_id,
                    message=str(exc),
                ))

        for concept in self.registry.list(prefix="product."):
            if concept.required:
                try:
                    value = self._get_source_value(payload, concept.target_path)
                except KeyError:
                    value = None
                if value in (None, ""):
                    issues.append(MappingIssue(
                        code="REQUIRED_CONCEPT_MISSING", severity="warning",
                        concept_id=concept.concept_id,
                        message=f"Required concept {concept.concept_id} has not been mapped.",
                    ))

        try:
            canonical = CanonicalProduct.model_validate(payload)
        except ValidationError as exc:
            issues.append(MappingIssue(
                code="CANONICAL_SCHEMA_VALIDATION_FAILED", severity="error",
                message=str(exc),
            ))
            canonical = None

        has_errors = any(issue.severity == "error" for issue in issues)
        has_warnings = any(issue.severity == "warning" for issue in issues)
        status: Literal["ready", "needs_review", "invalid"] = (
            "invalid" if has_errors else "needs_review" if has_warnings else "ready"
        )
        return MappingResult(
            provider=normalized_provider, status=status, canonical=canonical,
            applied_rule_ids=applied_rule_ids, issues=issues,
        )