"""Phase 5.5 deterministic execution gate helpers.

This module deliberately contains no provider clients and performs no network
calls. It builds auditable dry-run results and fails closed for live execution.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any


def stable_attempt_key(*, workspace_id: str, operation_id: str, authorization_id: str,
                       idempotency_key: str, mode: str, adapter_enabled: bool = False,
                       write_capability_hash: str | None = None,
                       retry_generation: str | None = None) -> str:
    """Bind a single dispatch to the content snapshot, not the approval's lifetime.

    A renewed approval must not create a second write attempt for the same
    approved operation. The capability state is included so an execution
    blocked while the operator kill switch is off does not block a later,
    separately enabled execution attempt.
    """
    payload = {
        "workspace_id": workspace_id,
        "operation_id": operation_id,
        "idempotency_key": idempotency_key,
        "mode": mode,
        "adapter_enabled": bool(adapter_enabled),
        "write_capability_hash": write_capability_hash,
        "retry_generation": retry_generation,
        "policy": "controlled-execution-v2-snapshot-bound",
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_attempt_result(*, mode: str, provider: str, operation_id: str,
                          idempotency_key: str, payload_hash: str) -> dict[str, Any]:
    """Return an explicit dry-run result or a fail-closed live execution result."""
    common = {
        "operation_id": operation_id,
        "provider": provider,
        "idempotency_key": idempotency_key,
        "payload_hash": payload_hash,
        "execution_enabled": False,
        "provider_call_performed": False,
        "writes_performed": 0,
    }
    if mode == "dry_run":
        return {
            **common,
            "status": "dry_run_completed",
            "reason_code": None,
            "message": "Preflight passed. This was an internal dry run; no provider request or data mutation occurred.",
        }
    return {
        **common,
        "status": "blocked",
        "reason_code": "PROVIDER_WRITE_ADAPTER_DISABLED",
        "message": "Live execution is disabled because no provider write adapter has been verified and enabled.",
    }