"""Workspace-scoped controlled execution attempts (dry-run only in Phase 5.5)."""
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.database import get_db_session
from app.models import (
    IntegrationConnection, WorkspaceMember, WorkspaceSyncEvent,
    WorkspaceSyncExecutionAttempt, WorkspaceSyncExecutionAuthorization,
    WorkspaceSyncOperation, WorkspaceSyncPayloadPreview, WorkspaceSyncRun,
)
from app.services.execution_engine import build_attempt_result, stable_attempt_key

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/sync", tags=["controlled-sync-execution"])


class ExecutionAttemptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["dry_run", "execute"] = "dry_run"


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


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
    """Run a no-network dry-run or record a blocked live-execution request."""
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
    fingerprint_pairs = (
        (authorization.logical_operation_key, operation.logical_operation_key),
        (authorization.idempotency_key, operation.idempotency_key),
        (authorization.payload_hash, operation.payload_hash),
        (authorization.source_snapshot_hash, operation.source_snapshot_hash),
        (authorization.target_snapshot_hash, operation.target_snapshot_hash),
        (authorization.mapping_profile_hash, operation.mapping_profile_hash),
    )
    if any(not left or left != right for left, right in fingerprint_pairs):
        raise HTTPException(status_code=409, detail="Approved fingerprints no longer match the operation. Request fresh safety checks and approval.")

    preview = await session.get(WorkspaceSyncPayloadPreview, operation.preview_id) if operation.preview_id else None
    if preview is None or preview.workspace_id != workspace_id or preview.run_id != run_id or preview.status != "ready_for_review":
        raise HTTPException(status_code=409, detail="A ready, workspace-scoped payload preview is required.")
    candidate = next((item for item in (preview.preview_json or {}).get("items", [])
                      if item.get("source_record_id") == operation.source_record_id
                      and item.get("target_record_id") == operation.target_record_id), None)
    if candidate is None or candidate.get("identity_status") != "matched_exact_sku":
        raise HTTPException(status_code=409, detail="The exact-identity candidate is missing from the approved preview.")
    if (candidate.get("payload_hash") != operation.payload_hash
        or candidate.get("source_snapshot_hash") != operation.source_snapshot_hash
        or candidate.get("target_snapshot_hash") != operation.target_snapshot_hash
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

    attempt_key = stable_attempt_key(
        workspace_id=str(workspace_id), operation_id=str(operation_id),
        authorization_id=str(authorization.id), idempotency_key=operation.idempotency_key,
        mode=body.mode,
    )
    existing = await session.scalar(select(WorkspaceSyncExecutionAttempt).where(
        WorkspaceSyncExecutionAttempt.workspace_id == workspace_id,
        WorkspaceSyncExecutionAttempt.attempt_key == attempt_key,
    ))
    if existing is not None:
        return {"attempt": _attempt_view(existing), "replayed": True,
                "message": "The same execution attempt was already recorded; no new attempt was created."}

    result = build_attempt_result(
        mode=body.mode, provider=target.provider, operation_id=str(operation.id),
        idempotency_key=operation.idempotency_key, payload_hash=operation.payload_hash,
    )
    attempt = WorkspaceSyncExecutionAttempt(
        workspace_id=workspace_id, run_id=run_id, operation_id=operation_id,
        authorization_id=authorization.id, attempt_key=attempt_key,
        idempotency_key=operation.idempotency_key, mode=body.mode,
        status=result["status"], reason_code=result["reason_code"],
        result_json=result, requested_by=identity.subject,
    )
    session.add(attempt)
    session.add(WorkspaceSyncEvent(
        workspace_id=workspace_id, run_id=run_id,
        severity="info" if body.mode == "dry_run" else "warning",
        event_code="SYNC_DRY_RUN_COMPLETED" if body.mode == "dry_run" else "SYNC_EXECUTION_BLOCKED",
        message=result["message"], source_record_id=operation.source_record_id,
        target_record_id=operation.target_record_id,
        details_json={"attempt_key": attempt_key, "reason_code": result["reason_code"],
                      "provider_call_performed": False, "writes_performed": 0},
    ))
    try:
        await session.commit()
    except IntegrityError:
        # A concurrent identical request may win the unique attempt-key race.
        await session.rollback()
        existing = await session.scalar(select(WorkspaceSyncExecutionAttempt).where(
            WorkspaceSyncExecutionAttempt.workspace_id == workspace_id,
            WorkspaceSyncExecutionAttempt.attempt_key == attempt_key,
        ))
        if existing is not None:
            return {"attempt": _attempt_view(existing), "replayed": True,
                    "message": "The same execution attempt was already recorded; no new attempt was created."}
        raise HTTPException(status_code=409, detail="The execution attempt could not be recorded because of a concurrent state change.") from None
    await session.refresh(attempt)
    return {"attempt": _attempt_view(attempt), "replayed": False,
            "message": result["message"]}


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
            "provider_writes_enabled": False}
