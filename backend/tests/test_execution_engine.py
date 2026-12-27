from app.services.execution_engine import build_attempt_result, stable_attempt_key


def test_execution_attempt_key_is_stable_and_mode_scoped():
    base = dict(
        workspace_id="workspace-1", operation_id="operation-1",
        authorization_id="approval-1", idempotency_key="a" * 64,
    )
    first = stable_attempt_key(**base, mode="dry_run")
    replay = stable_attempt_key(**base, mode="dry_run")
    live = stable_attempt_key(**base, mode="execute")
    assert first == replay
    assert first != live
    assert len(first) == 64


def test_dry_run_never_calls_provider_or_writes_data():
    result = build_attempt_result(
        mode="dry_run", provider="generic_rest", operation_id="operation-1",
        idempotency_key="a" * 64, payload_hash="b" * 64,
    )
    assert result["status"] == "dry_run_completed"
    assert result["execution_enabled"] is False
    assert result["provider_call_performed"] is False
    assert result["writes_performed"] == 0


def test_live_execution_fails_closed_without_verified_write_adapter():
    result = build_attempt_result(
        mode="execute", provider="example_ecommerce", operation_id="operation-1",
        idempotency_key="a" * 64, payload_hash="b" * 64,
    )
    assert result["status"] == "blocked"
    assert result["reason_code"] == "PROVIDER_WRITE_ADAPTER_DISABLED"
    assert result["provider_call_performed"] is False
    assert result["writes_performed"] == 0


def test_attempt_key_does_not_change_when_approval_is_renewed():
    base = dict(
        workspace_id="workspace-1", operation_id="operation-1",
        idempotency_key="a" * 64, mode="execute", adapter_enabled=True,
    )
    first = stable_attempt_key(**base, authorization_id="approval-1")
    renewed = stable_attempt_key(**base, authorization_id="approval-2")
    assert first == renewed


def test_attempt_key_changes_when_destination_adapter_admission_changes():
    base = dict(
        workspace_id="workspace-1", operation_id="operation-1",
        authorization_id="approval-1", idempotency_key="a" * 64,
        mode="execute",
    )
    disabled = stable_attempt_key(**base, adapter_enabled=False)
    enabled = stable_attempt_key(**base, adapter_enabled=True)
    assert disabled != enabled


def test_new_approval_can_create_distinct_retry_generation():
    base = dict(
        workspace_id="workspace-1", operation_id="operation-1",
        authorization_id="approval-1", idempotency_key="a" * 64,
        mode="execute", adapter_enabled=True,
    )
    first = stable_attempt_key(**base)
    safe_retry = stable_attempt_key(**base, retry_generation="approval-2")
    assert first != safe_retry