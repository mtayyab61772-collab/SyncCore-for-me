"""Provider-neutral destination write contracts with optimistic concurrency and read-back.

These contracts define adapter behavior only. They do not dispatch writes or
grant execution authorization; the controlled execution gate remains separate.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Literal, Mapping, Protocol, runtime_checkable
from uuid import UUID

from app.core.connector_contracts import ConnectionContext, ReadConnector


_HASH_RE = re.compile(r"^[a-f0-9]{64}$")
_PROVIDER_RE = re.compile(r"^[a-z][a-z0-9_]{1,59}$")
_ENTITY_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,99}$")


class DestinationWriteContractError(ValueError):
    """An adapter request or receipt violates the shared write contract."""


def _validate_json_value(value: Any, path: str = "$") -> None:
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise DestinationWriteContractError(f"{path} must be finite.")
        return
    if isinstance(value, Mapping):
        for key, child in value.items():
            if not isinstance(key, str):
                raise DestinationWriteContractError(f"{path} object keys must be strings.")
            _validate_json_value(child, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            _validate_json_value(child, f"{path}[{index}]")
        return
    raise DestinationWriteContractError(f"{path} contains a non-JSON value.")


def _freeze_json_value(value: Any) -> Any:
    """Recursively detach and freeze nested JSON objects and arrays."""
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze_json_value(child) for key, child in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_json_value(child) for child in value)
    return value


def _thaw_json_value(value: Any) -> Any:
    """Convert frozen contract data back to ordinary JSON-compatible containers."""
    if isinstance(value, Mapping):
        return {key: _thaw_json_value(child) for key, child in value.items()}
    if isinstance(value, tuple):
        return [_thaw_json_value(child) for child in value]
    return value


def canonical_payload_hash(payload: Mapping[str, Any]) -> str:
    """Hash a deterministic JSON representation of an adapter payload."""
    if not isinstance(payload, Mapping) or not payload:
        raise DestinationWriteContractError("A non-empty JSON object payload is required.")
    _validate_json_value(payload)
    try:
        encoded = json.dumps(
            _thaw_json_value(payload), sort_keys=True, separators=(",", ":"),
            ensure_ascii=False, allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        raise DestinationWriteContractError("Payload must be a finite JSON object.") from None
    return hashlib.sha256(encoded).hexdigest()


def _require_text(value: Any, field_name: str, *, maximum: int = 512) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise DestinationWriteContractError(
            f"{field_name} must be non-empty text of at most {maximum} characters."
        )


@dataclass(frozen=True, slots=True)
class DestinationWriteRequest:
    """Immutable identity and fingerprint envelope for one approved provider mutation."""

    operation_id: str
    workspace_id: UUID
    connection_id: UUID
    provider: str
    entity_type: str
    external_record_id: str
    idempotency_key: str
    payload: Mapping[str, Any]
    payload_hash: str
    expected_provider_version: str
    target_schema_hash: str
    mapping_profile_hash: str

    def __post_init__(self) -> None:
        for name in ("operation_id", "external_record_id", "idempotency_key",
                     "expected_provider_version"):
            _require_text(getattr(self, name), name)
        if not isinstance(self.workspace_id, UUID) or not isinstance(self.connection_id, UUID):
            raise DestinationWriteContractError("Workspace and connection IDs must be UUID values.")
        if not isinstance(self.provider, str) or not _PROVIDER_RE.fullmatch(self.provider):
            raise DestinationWriteContractError("provider must be a normalized connector key.")
        if not isinstance(self.entity_type, str) or not _ENTITY_RE.fullmatch(self.entity_type):
            raise DestinationWriteContractError("entity_type must be a normalized entity key.")
        for name in ("payload_hash", "target_schema_hash", "mapping_profile_hash"):
            value = getattr(self, name)
            if not isinstance(value, str) or not _HASH_RE.fullmatch(value):
                raise DestinationWriteContractError(f"{name} must be a lowercase SHA-256 hex digest.")
        actual_hash = canonical_payload_hash(self.payload)
        if actual_hash != self.payload_hash:
            raise DestinationWriteContractError("payload_hash does not match the exact payload.")
        # Deep-copy and freeze nested dictionaries/lists after validating the exact hash.
        object.__setattr__(self, "payload", _freeze_json_value(self.payload))


@dataclass(frozen=True, slots=True)
class ProviderWriteReceipt:
    """Provider acknowledgement. 'unknown' must never be treated as success."""

    provider: str
    entity_type: str
    external_record_id: str
    idempotency_key: str
    outcome: Literal["accepted", "rejected", "unknown"]
    provider_request_id: str | None = None
    resulting_provider_version: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.provider, str) or not _PROVIDER_RE.fullmatch(self.provider):
            raise DestinationWriteContractError("Receipt provider is invalid.")
        if not isinstance(self.entity_type, str) or not _ENTITY_RE.fullmatch(self.entity_type):
            raise DestinationWriteContractError("Receipt entity_type is invalid.")
        for name in ("external_record_id", "idempotency_key"):
            _require_text(getattr(self, name), name)
        if self.outcome not in {"accepted", "rejected", "unknown"}:
            raise DestinationWriteContractError("Receipt outcome is not supported.")
        for name in ("provider_request_id", "resulting_provider_version"):
            value = getattr(self, name)
            if value is not None:
                _require_text(value, name)


@dataclass(frozen=True, slots=True)
class ProviderReadback:
    """Fresh provider record read after a write attempt."""

    provider: str
    entity_type: str
    external_record_id: str
    provider_version: str
    fields: Mapping[str, Any]

    def __post_init__(self) -> None:
        if not isinstance(self.provider, str) or not _PROVIDER_RE.fullmatch(self.provider):
            raise DestinationWriteContractError("Read-back provider is invalid.")
        if not isinstance(self.entity_type, str) or not _ENTITY_RE.fullmatch(self.entity_type):
            raise DestinationWriteContractError("Read-back entity_type is invalid.")
        for name in ("external_record_id", "provider_version"):
            _require_text(getattr(self, name), name)
        if not isinstance(self.fields, Mapping):
            raise DestinationWriteContractError("Read-back fields must be a JSON object.")
        _validate_json_value(self.fields)
        object.__setattr__(self, "fields", _freeze_json_value(self.fields))


@dataclass(frozen=True, slots=True)
class WriteReconciliationResult:
    status: Literal["verified", "reconciliation_required", "identity_mismatch"]
    reason_code: str | None
    mismatched_fields: tuple[str, ...] = ()


def _flatten_payload(value: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    flattened: dict[str, Any] = {}
    for key, child in value.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(child, Mapping) and child:
            flattened.update(_flatten_payload(child, path))
        else:
            flattened[path] = child
    return flattened


def _read_path(value: Mapping[str, Any], path: str) -> Any:
    current: Any = value
    for segment in path.split("."):
        if not isinstance(current, Mapping) or segment not in current:
            return _MISSING
        current = current[segment]
    return current


_MISSING = object()


def reconcile_destination_write(
    request: DestinationWriteRequest,
    receipt: ProviderWriteReceipt,
    readback: ProviderReadback | None,
) -> WriteReconciliationResult:
    """Verify a provider write receipt and exact post-write field values.

    Unknown or rejected mutation outcomes are never promoted to success. A
    mismatched record identity is reported separately to prevent cross-record
    reconciliation.
    """
    expected_identity = (
        request.provider, request.entity_type, request.external_record_id,
        request.idempotency_key,
    )
    receipt_identity = (
        receipt.provider, receipt.entity_type, receipt.external_record_id,
        receipt.idempotency_key,
    )
    if receipt_identity != expected_identity:
        return WriteReconciliationResult(
            status="identity_mismatch", reason_code="PROVIDER_RECEIPT_IDENTITY_MISMATCH"
        )
    if receipt.outcome != "accepted":
        reason = (
            "PROVIDER_WRITE_OUTCOME_UNKNOWN"
            if receipt.outcome == "unknown"
            else "PROVIDER_WRITE_REJECTED"
        )
        return WriteReconciliationResult(
            status="reconciliation_required", reason_code=reason
        )
    if readback is None:
        return WriteReconciliationResult(
            status="reconciliation_required", reason_code="POST_WRITE_READBACK_MISSING"
        )
    readback_identity = (
        readback.provider, readback.entity_type, readback.external_record_id
    )
    if readback_identity != expected_identity[:3]:
        return WriteReconciliationResult(
            status="identity_mismatch", reason_code="POST_WRITE_READBACK_IDENTITY_MISMATCH"
        )
    if (
        receipt.resulting_provider_version is not None
        and receipt.resulting_provider_version != readback.provider_version
    ):
        return WriteReconciliationResult(
            status="reconciliation_required",
            reason_code="POST_WRITE_VERSION_MISMATCH",
        )
    expected_fields = _flatten_payload(request.payload)
    mismatches = tuple(sorted(
        path for path, expected in expected_fields.items()
        if (observed := _read_path(readback.fields, path)) is _MISSING
        or observed != expected
    ))
    if mismatches:
        return WriteReconciliationResult(
            status="reconciliation_required",
            reason_code="POST_WRITE_VALUE_MISMATCH",
            mismatched_fields=mismatches,
        )
    return WriteReconciliationResult(status="verified", reason_code=None)


@runtime_checkable
class DestinationWriteConnector(ReadConnector, Protocol):
    """Optional adapter contract for idempotent, version-guarded destination writes."""

    async def apply_destination_write(
        self, request: DestinationWriteRequest, context: ConnectionContext
    ) -> ProviderWriteReceipt:
        ...

    async def read_back_destination_record(
        self, request: DestinationWriteRequest, context: ConnectionContext
    ) -> ProviderReadback:
        ...