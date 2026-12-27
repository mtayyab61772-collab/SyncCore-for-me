"""Workspace-scoped, approval-bound controlled execution (Phase 5.27)."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.core.destination_write_contracts import (
    DestinationWriteConnector,
    DestinationWriteContractError,
    DestinationWriteRequest,
    canonical_payload_hash,
    reconcile_destination_write,
)
from app.database import get_db_session
from app.models import (
    IntegrationConnection, WorkspaceMember, WorkspaceSyncEvent,
    WorkspaceSyncExecutionAttempt, WorkspaceSyncExecutionAuthorization,
    WorkspaceSyncOperation, WorkspaceSyncPayloadPreview, WorkspaceSyncRun,
)
from app.services.credential_resolver import resolve_connection_credentials
from app.services.execution_engine import build_attempt_result, stable_attempt_key
from app.services.provider_entity_capabilities import destination_write_capability
from app.services.secret_store import SecretStoreError, get_secret_store
from app.services.target_execution_lock import TargetExecutionLockError, acquire_target_execution_lock
from app.services.workspace_connectors import WorkspaceConnectorError, build_workspace_connector

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/sync", tags=["controlled-sync-execution"])


class ExecutionAttemptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["dry_run", "execute"] = "dry_run"


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _destination_adapter_contract_hash(provider: str, entity_type: str) -> str:
    contract = {
        "provider": provider,
        "entity_type": entity_type,
        "contract_version": "synccore-destination-write-v1",
    }
    encoded = json.dumps(contract, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


async def _active_member(workspace_id: UUID, identity: AuthenticatedIdentity, session: AsyncSession) -> WorkspaceMember:
    member = await session.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.identity_provider == identity.issuer,
        WorkspaceMember.external_user_id == identity.subject,
        WorkspaceMember.status == "active",
    ))
    if member is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    if member.role not in {"owner", "admin"}:
        raise HTTPException(status_code=403, detail="Workspace owner or admin role is required to start an execution attempt.")
    return member


def _attempt_view(row: WorkspaceSyncExecutionAttempt) -> dict[str, Any]:
    return {
        "id": str(row.id), "workspace_id": str(row.workspace_id),
        "run_id": str(row.run_id), "operation_id": str(row.operation_id),
        "authorization_id": str(row.authorization_id), "attempt_key": row.attempt_key,
        "idempotency_key": row.idempotency_key, "mode": row.mode,
        "status": row.status, "reason_code": row.reason_code,
        "result": row.result_json or {}, "requested_by": row.requested_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@router.post("/runs/{run_id}/operations/{operation_id}/execution-attempts", status_code=201)
async def create_execution_attempt(
    workspace_id: UUID, run_id: UUID, operation_id: UUID, body: ExecutionAttemptRequest,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Execute one approved destination operation or record a safe blocked outcome.

    The attempt is committed as in_progress before a provider mutation is sent.
    Duplicate requests replay the ledger entry instead of issuing a second write.
    Ambiguous mutation outcomes require reconciliation and are never auto-retried.
    """
    await _active_member(workspace_id, identity, session)
    run = await session.scalar(select(WorkspaceSyncRun).where(
        WorkspaceSyncRun.workspace_id == workspace_id, WorkspaceSyncRun.id == run_id,
    ))
    operation = await session.scalar(select(WorkspaceSyncOperation).where(
        WorkspaceSyncOperation.workspace_id == workspace_id,
        WorkspaceSyncOperation.run_id == run_id,
        WorkspaceSyncOperation.id == operation_id,
    ))
    if run is None or operation is None:
        raise HTTPException(status_code=404, detail="Workspace sync run or operation was not found.")
    if operation.status != "ready_for_review" or operation.conflict_codes_json:
        raise HTTPException(status_code=409, detail="Only conflict-free operations can enter the execution gate.")
    if (operation.source_connection_id != run.source_connection_id
        or operation.target_connection_id != run.target_connection_id
        or operation.source_provider != run.source_provider
        or operation.target_provider != run.target_provider
        or operation.entity_type != run.entity_type):
        raise HTTPException(status_code=409, detail="Operation scope does not match its synchronization run.")

    authorization = await session.scalar(select(WorkspaceSyncExecutionAuthorization).where(
        WorkspaceSyncExecutionAuthorization.workspace_id == workspace_id,
        WorkspaceSyncExecutionAuthorization.run_id == run_id,
        WorkspaceSyncExecutionAuthorization.operation_id == operation_id,
        WorkspaceSyncExecutionAuthorization.status == "approved",
    ).order_by(WorkspaceSyncExecutionAuthorization.decided_at.desc()))
    now = datetime.now(timezone.utc)
    safety_seen_at = _utc(operation.last_seen_at)
    if safety_seen_at is None or now - safety_seen_at > timedelta(minutes=5):
        raise HTTPException(status_code=409, detail="The safety check is stale. Run a fresh safety check before attempting execution.")
    if authorization is None or _utc(authorization.expires_at) <= now:
        raise HTTPException(status_code=409, detail="A current, approved two-person authorization is required.")
    if authorization.requested_by == authorization.decided_by or authorization.decided_by is None:
        raise HTTPException(status_code=409, detail="The approval does not satisfy separation of duties.")
    if authorization.target_connection_id != operation.target_connection_id:
        raise HTTPException(status_code=409, detail="The authorization target connection does not match the operation.")
    operation_schema_hash = (operation.metadata_json or {}).get("target_schema_hash")
    write_capability = destination_write_capability(operation.target_provider, operation.entity_type)
    if (
        not isinstance(operation_schema_hash, str)
        or len(operation_schema_hash) != 64
        or any(character not in "0123456789abcdef" for character in operation_schema_hash)
    ):
        raise HTTPException(status_code=409, detail="The operation has no valid target schema fingerprint. Run a fresh schema-aware safety check and request approval again.")
    fingerprint_pairs = (
        (authorization.logical_operation_key, operation.logical_operation_key),
        (authorization.idempotency_key, operation.idempotency_key),
        (authorization.payload_hash, operation.payload_hash),
        (authorization.source_snapshot_hash, operation.source_snapshot_hash),
        (authorization.target_snapshot_hash, operation.target_snapshot_hash),
        (authorization.target_schema_hash, operation_schema_hash),
        (authorization.write_capability_hash, write_capability.policy_hash),
        (authorization.mapping_profile_hash, operation.mapping_profile_hash),
    )
    if any(not left or left != right for left, right in fingerprint_pairs):
        raise HTTPException(status_code=409, detail="Approved fingerprints no longer match the operation. Request fresh safety checks and approval.")
    if authorization.target_provider_version != operation.target_provider_version:
        raise HTTPException(status_code=409, detail="The approved provider version no longer matches the operation.")

    preview = await session.get(WorkspaceSyncPayloadPreview, operation.preview_id) if operation.preview_id else None
    if preview is None or preview.workspace_id != workspace_id or preview.run_id != run_id or preview.status != "ready_for_review":
        raise HTTPException(status_code=409, detail="A ready, workspace-scoped payload preview is required.")
    if (preview.preview_json or {}).get("target_schema_hash") != operation_schema_hash:
        raise HTTPException(status_code=409, detail="The target schema fingerprint no longer matches the approved preview.")
    candidate = next((item for item in (preview.preview_json or {}).get("items", [])
                      if item.get("source_record_id") == operation.source_record_id
                      and item.get("target_record_id") == operation.target_record_id), None)
    if candidate is None or candidate.get("identity_status") != "matched_exact_sku":
        raise HTTPException(status_code=409, detail="The exact-identity candidate is missing from the approved preview.")
    if (candidate.get("payload_hash") != operation.payload_hash
        or candidate.get("source_snapshot_hash") != operation.source_snapshot_hash
        or candidate.get("target_snapshot_hash") != operation.target_snapshot_hash
        or candidate.get("target_provider_version") != operation.target_provider_version
        or candidate.get("profile_hash") != operation.mapping_profile_hash):
        raise HTTPException(status_code=409, detail="Payload preview fingerprints changed after approval.")

    connections = (await session.scalars(select(IntegrationConnection).where(
        IntegrationConnection.workspace_id == workspace_id,
        IntegrationConnection.id.in_([run.source_connection_id, run.target_connection_id]),
    ))).all()
    by_id = {row.id: row for row in connections}
    source, target = by_id.get(run.source_connection_id), by_id.get(run.target_connection_id)
    if source is None or target is None or source.status != "connected" or target.status != "connected":
        raise HTTPException(status_code=409, detail="Both workspace connections must remain connected.")

    adapter_enabled = bool(body.mode == "execute" and write_capability.admitted)
    attempt_key_arguments = {
        "workspace_id": str(workspace_id),
        "operation_id": str(operation_id),
        "authorization_id": str(authorization.id),
        "idempotency_key": operation.idempotency_key,
        "mode": body.mode,
        "adapter_enabled": adapter_enabled,
        "write_capability_hash": write_capability.policy_hash,
    }
    attempt_key = stable_attempt_key(**attempt_key_arguments)
    existing = await session.scalar(select(WorkspaceSyncExecutionAttempt).where(
        WorkspaceSyncExecutionAttempt.workspace_id == workspace_id,
        WorkspaceSyncExecutionAttempt.attempt_key == attempt_key,
    ))
    if (
        existing is not None
        and body.mode == "execute"
        and existing.status in {"blocked", "failed"}
        and (existing.result_json or {}).get("provider_write_performed") is False
        and existing.authorization_id != authorization.id
    ):
        # A new two-person approval may retry only a terminal attempt that proves
        # no provider mutation occurred. Unknown outcomes and any write result
        # remain pinned to the original idempotency key and cannot be retried.
        attempt_key = stable_attempt_key(
            **attempt_key_arguments,
            retry_generation=str(authorization.id),
        )
        existing = await session.scalar(select(WorkspaceSyncExecutionAttempt).where(
            WorkspaceSyncExecutionAttempt.workspace_id == workspace_id,
            WorkspaceSyncExecutionAttempt.attempt_key == attempt_key,
        ))
    if existing is not None:
        return {"attempt": _attempt_view(existing), "replayed": True,
                "message": "This execution attempt already exists. SyncCore will not dispatch a duplicate provider mutation."}

    adapter = None
    if body.mode == "dry_run":
        result = build_attempt_result(
            mode=body.mode, provider=target.provider, operation_id=str(operation.id),
            idempotency_key=operation.idempotency_key, payload_hash=operation.payload_hash,
        )
    elif not write_capability.admitted:
        result = {
            "operation_id": str(operation.id), "provider": target.provider,
            "entity_type": operation.entity_type,
            "idempotency_key": operation.idempotency_key, "payload_hash": operation.payload_hash,
            "status": "blocked", "reason_code": write_capability.block_reason,
            "write_capability_hash": write_capability.policy_hash,
            "write_capability_admitted": False,
            "execution_enabled": False, "provider_call_performed": False,
            "provider_write_performed": False, "writes_performed": 0,
            "message": "No qualified destination writer is admitted for this provider/entity. No provider request was sent.",
        }
    else:
        payload_preview = candidate.get("payload_preview") or {}
        staging_payload = payload_preview.get("payload")
        if (payload_preview.get("status") != "ready_for_review"
            or payload_preview.get("payload_format") != "synccore_staging_contract_not_provider_api_request"
            or not isinstance(staging_payload, dict) or not staging_payload):
            raise HTTPException(status_code=409, detail="The approved destination staging payload is missing or is not ready.")
        try:
            staging_payload_hash = canonical_payload_hash(staging_payload)
        except DestinationWriteContractError:
            raise HTTPException(status_code=409, detail="The approved destination payload is not a valid canonical JSON object.") from None
        if staging_payload_hash != operation.payload_hash:
            raise HTTPException(status_code=409, detail="The destination payload hash does not match the approved operation fingerprint.")
        try:
            credentials = await resolve_connection_credentials(
                workspace_id=workspace_id, connection_id=target.id, identity=identity,
                session=session, secret_store=get_secret_store(),
            )
            connector = build_workspace_connector(target, credentials)
            if not isinstance(connector, DestinationWriteConnector):
                raise WorkspaceConnectorError(
                    "The selected destination connector does not implement the shared destination-write contract."
                )
            if (
                connector.provider != target.provider
                or connector.context.connection_id != target.id
                or connector.context.workspace_id != workspace_id
            ):
                raise WorkspaceConnectorError(
                    "The destination writer is not bound to the selected workspace target connection."
                )
            adapter = connector
        except HTTPException:
            raise
        except (WorkspaceConnectorError, SecretStoreError, OSError):
            raise HTTPException(status_code=409, detail="The workspace destination credentials or connector configuration are unavailable.") from None
        result = {
            "operation_id": str(operation.id), "provider": target.provider,
            "entity_type": operation.entity_type,
            "idempotency_key": operation.idempotency_key, "payload_hash": operation.payload_hash,
            "status": "in_progress", "reason_code": None,
            "execution_enabled": True, "provider_call_performed": False,
            "provider_write_performed": False, "writes_performed": 0,
            "target_schema_hash": operation_schema_hash,
            "adapter_contract_hash": _destination_adapter_contract_hash(target.provider, operation.entity_type),
            "write_capability_hash": write_capability.policy_hash,
            "write_capability_admitted": write_capability.admitted,
            "mapping_profile_hash": operation.mapping_profile_hash,
            "message": "The approved destination execution attempt was reserved. Provider preflight and mutation are starting.",
        }

    attempt = WorkspaceSyncExecutionAttempt(
        workspace_id=workspace_id, run_id=run_id, operation_id=operation_id,
        authorization_id=authorization.id, attempt_key=attempt_key,
        idempotency_key=operation.idempotency_key, mode=body.mode,
        status=result["status"], reason_code=result.get("reason_code"),
        result_json=result, requested_by=identity.subject,
    )
    session.add(attempt)
    session.add(WorkspaceSyncEvent(
        workspace_id=workspace_id, run_id=run_id,
        severity="info" if body.mode == "dry_run" else ("warning" if result["status"] == "blocked" else "info"),
        event_code=(
            "SYNC_DRY_RUN_COMPLETED" if body.mode == "dry_run"
            else ("SYNC_EXECUTION_STARTED" if result["status"] == "in_progress" else "SYNC_EXECUTION_BLOCKED")
        ),
        message=result["message"], source_record_id=operation.source_record_id,
        target_record_id=operation.target_record_id,
        details_json={"attempt_key": attempt_key, "reason_code": result.get("reason_code"),
                      "provider_call_performed": result.get("provider_call_performed", False),
                      "writes_performed": result.get("writes_performed", 0)},
    ))
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        existing = await session.scalar(select(WorkspaceSyncExecutionAttempt).where(
            WorkspaceSyncExecutionAttempt.workspace_id == workspace_id,
            WorkspaceSyncExecutionAttempt.attempt_key == attempt_key,
        ))
        if existing is not None:
            return {"attempt": _attempt_view(existing), "replayed": True,
                    "message": "A concurrent request already reserved this attempt. No duplicate provider mutation was dispatched."}
        raise HTTPException(status_code=409, detail="The execution attempt could not be reserved because of a concurrent state change.") from None

    # The durable attempt is reserved first. Then acquire the database mutex
    # for this workspace/connection/product and keep it until result commit.
    if adapter is not None:
        try:
            await acquire_target_execution_lock(
                session,
                workspace_id=workspace_id,
                target_connection_id=target.id,
                target_record_id=operation.target_record_id,
            )
            write_request = DestinationWriteRequest(
                operation_id=str(operation.id),
                workspace_id=workspace_id,
                connection_id=target.id,
                provider=target.provider,
                entity_type=operation.entity_type,
                external_record_id=operation.target_record_id,
                idempotency_key=operation.idempotency_key,
                payload=staging_payload,
                payload_hash=staging_payload_hash,
                expected_provider_version=operation.target_provider_version,
                target_schema_hash=operation_schema_hash,
                mapping_profile_hash=operation.mapping_profile_hash,
            )
            receipt = await adapter.apply_destination_write(write_request, adapter.context)
            readback = None
            if receipt.outcome == "accepted":
                try:
                    readback = await adapter.read_back_destination_record(write_request, adapter.context)
                except Exception:
                    # A successful mutation acknowledgement without a fresh read-back
                    # is never promoted to success; preserve the durable attempt.
                    readback = None
            reconciliation = reconcile_destination_write(write_request, receipt, readback)
            verified = reconciliation.status == "verified"
            result = {
                "operation_id": str(operation.id),
                "provider": target.provider,
                "entity_type": operation.entity_type,
                "idempotency_key": operation.idempotency_key,
                "payload_hash": operation.payload_hash,
                "target_schema_hash": write_request.target_schema_hash,
                "adapter_contract_hash": _destination_adapter_contract_hash(target.provider, operation.entity_type),
                "write_capability_hash": write_capability.policy_hash,
                "write_capability_admitted": write_capability.admitted,
                "mapping_profile_hash": write_request.mapping_profile_hash,
                "status": "succeeded" if verified else "reconciliation_required",
                "reason_code": reconciliation.reason_code,
                "execution_enabled": True,
                "provider_call_performed": True,
                "provider_write_performed": (
                    True if receipt.outcome == "accepted"
                    else (None if receipt.outcome == "unknown" else False)
                ),
                "writes_performed": 1 if receipt.outcome == "accepted" else 0,
                "provider_outcome": receipt.outcome,
                "provider_version": readback.provider_version if readback else receipt.resulting_provider_version,
                "updated_fields": sorted(staging_payload),
                "mismatched_fields": list(reconciliation.mismatched_fields),
                "reconciliation_status": reconciliation.status,
                "message": (
                    "Destination update was verified through the shared write contract."
                    if verified else
                    "Destination write outcome is not verified. Reconcile the target before any retry."
                ),
            }
        except TargetExecutionLockError:
            result = {
                "operation_id": str(operation.id), "provider": target.provider,
                "idempotency_key": operation.idempotency_key, "payload_hash": operation.payload_hash,
                "status": "blocked", "reason_code": "TARGET_EXECUTION_LOCK_UNAVAILABLE",
                "execution_enabled": True, "provider_call_performed": False,
                "provider_write_performed": False, "writes_performed": 0,
                "message": "The target record execution lock could not be acquired. No destination mutation was sent.",
            }
        except Exception:
            result = {
                "operation_id": str(operation.id), "provider": target.provider,
                "idempotency_key": operation.idempotency_key, "payload_hash": operation.payload_hash,
                "status": "reconciliation_required", "reason_code": "EXECUTION_OUTCOME_UNKNOWN",
                "execution_enabled": True, "provider_call_performed": True,
                "provider_write_performed": None, "writes_performed": 0,
                "message": "The execution path ended unexpectedly. Reconcile the destination record before any retry.",
            }

        attempt.status = result["status"]
        attempt.reason_code = result.get("reason_code")
        attempt.result_json = result
        event_code = (
            "SYNC_EXECUTION_SUCCEEDED" if result["status"] == "succeeded"
            else ("SYNC_RECONCILIATION_REQUIRED" if result["status"] == "reconciliation_required" else "SYNC_EXECUTION_BLOCKED")
        )
        session.add(WorkspaceSyncEvent(
            workspace_id=workspace_id, run_id=run_id,
            severity="info" if result["status"] == "succeeded" else "warning",
            event_code=event_code, message=result["message"],
            source_record_id=operation.source_record_id, target_record_id=operation.target_record_id,
            details_json={
                "attempt_key": attempt_key, "reason_code": result.get("reason_code"),
                "provider_call_performed": result.get("provider_call_performed"),
                "provider_write_performed": result.get("provider_write_performed"),
                "writes_performed": result.get("writes_performed"),
            },
        ))
        await session.commit()

    await session.refresh(attempt)
    return {"attempt": _attempt_view(attempt), "replayed": False, "message": result["message"]}

@router.get("/runs/{run_id}/execution-attempts")
async def list_execution_attempts(
    workspace_id: UUID, run_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    member = await session.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.identity_provider == identity.issuer,
        WorkspaceMember.external_user_id == identity.subject,
        WorkspaceMember.status == "active",
    ))
    if member is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    run = await session.scalar(select(WorkspaceSyncRun).where(
        WorkspaceSyncRun.workspace_id == workspace_id, WorkspaceSyncRun.id == run_id,
    ))
    if run is None:
        raise HTTPException(status_code=404, detail="Workspace synchronization run was not found.")
    rows = (await session.scalars(select(WorkspaceSyncExecutionAttempt).where(
        WorkspaceSyncExecutionAttempt.workspace_id == workspace_id,
        WorkspaceSyncExecutionAttempt.run_id == run_id,
    ).order_by(WorkspaceSyncExecutionAttempt.created_at.desc()))).all()
    return {"items": [_attempt_view(row) for row in rows], "count": len(rows),
            "provider_writes_enabled": False, "supported_write_providers": []}