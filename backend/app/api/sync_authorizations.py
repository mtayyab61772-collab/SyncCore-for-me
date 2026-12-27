"""Two-person, schema-bound approval prerequisite for controlled sync execution.

This module does not execute jobs or call provider write endpoints. Approval
binds the exact operation and target schema; dispatch remains separately gated
by the controlled execution endpoint and the provider kill switch.
"""
from datetime import datetime, timedelta, timezone
import re
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.database import get_db_session
from app.models import (
    IntegrationConnection,
    WorkspaceMember,
    WorkspaceSyncEvent,
    WorkspaceSyncExecutionAuthorization,
    WorkspaceSyncExecutionAuthorizationAudit,
    WorkspaceSyncOperation,
    WorkspaceSyncPayloadPreview,
    WorkspaceSyncRun,
)
from app.services.provider_entity_capabilities import destination_write_capability

router = APIRouter(
    prefix="/api/v1/workspaces/{workspace_id}/sync",
    tags=["sync-execution-approval"],
)

REQUEST_TTL = timedelta(minutes=15)
APPROVAL_TTL = timedelta(minutes=10)
SAFETY_FRESHNESS = timedelta(minutes=5)


class AuthorizationRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=8, max_length=1000)


class AuthorizationDecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved: bool
    note: str = Field(min_length=5, max_length=1000)


class AuthorizationRevocationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=5, max_length=1000)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


async def _member(
    workspace_id: UUID,
    identity: AuthenticatedIdentity,
    session: AsyncSession,
) -> WorkspaceMember:
    row = await session.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.identity_provider == identity.issuer,
        WorkspaceMember.external_user_id == identity.subject,
        WorkspaceMember.status == "active",
    ))
    if row is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    return row


def _require_admin(member: WorkspaceMember) -> None:
    if member.role not in {"owner", "admin"}:
        raise HTTPException(status_code=403, detail="Workspace owner or admin role is required for this decision.")


def _authorization_view(row: WorkspaceSyncExecutionAuthorization) -> dict[str, Any]:
    now = _now()
    stored_status = row.status
    effective_status = stored_status
    if stored_status in {"pending", "approved"} and _as_utc(row.expires_at) <= now:
        effective_status = "expired"
    approved_active = effective_status == "approved"
    return {
        "id": str(row.id),
        "workspace_id": str(row.workspace_id),
        "run_id": str(row.run_id),
        "operation_id": str(row.operation_id),
        "target_connection_id": str(row.target_connection_id),
        "logical_operation_key": row.logical_operation_key,
        "idempotency_key": row.idempotency_key,
        "payload_hash": row.payload_hash,
        "source_snapshot_hash": row.source_snapshot_hash,
        "target_snapshot_hash": row.target_snapshot_hash,
        "target_provider_version": row.target_provider_version,
        "target_schema_hash": row.target_schema_hash,
        "write_capability_hash": row.write_capability_hash,
        "mapping_profile_hash": row.mapping_profile_hash,
        "approval_policy_version": row.approval_policy_version,
        "status": effective_status,
        "requested_by": row.requested_by,
        "request_reason": row.request_reason,
        "decided_by": row.decided_by,
        "decision_note": row.decision_note,
        "requested_at": row.requested_at.isoformat() if row.requested_at else None,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "approval_gate_passed": approved_active,
        "provider_writes_authorized": False,
        "execution_enabled": False,
        "writes_performed": 0,
        "scope_notice": (
            "This is a two-person SyncCore approval record for a future execution layer. "
            "It does not enable or authorize provider API writes."
        ),
    }


def _audit(
    *,
    workspace_id: UUID,
    authorization_id: UUID,
    action: str,
    actor_id: str,
    note: str,
    metadata: dict[str, Any] | None = None,
) -> WorkspaceSyncExecutionAuthorizationAudit:
    return WorkspaceSyncExecutionAuthorizationAudit(
        workspace_id=workspace_id,
        authorization_id=authorization_id,
        action=action,
        actor_id=actor_id,
        note=note,
        metadata_json=metadata or {},
    )


async def _load_run_and_operation(
    workspace_id: UUID,
    run_id: UUID,
    operation_id: UUID,
    session: AsyncSession,
) -> tuple[WorkspaceSyncRun, WorkspaceSyncOperation]:
    run = await session.scalar(select(WorkspaceSyncRun).where(
        WorkspaceSyncRun.workspace_id == workspace_id,
        WorkspaceSyncRun.id == run_id,
    ))
    if run is None:
        raise HTTPException(status_code=404, detail="Workspace synchronization run was not found.")
    operation = await session.scalar(select(WorkspaceSyncOperation).where(
        WorkspaceSyncOperation.workspace_id == workspace_id,
        WorkspaceSyncOperation.run_id == run_id,
        WorkspaceSyncOperation.id == operation_id,
    ))
    if operation is None:
        raise HTTPException(status_code=404, detail="Workspace sync operation was not found.")
    return run, operation


async def _validate_approval_basis(
    workspace_id: UUID,
    run: WorkspaceSyncRun,
    operation: WorkspaceSyncOperation,
    session: AsyncSession,
) -> None:
    if (
        operation.source_connection_id != run.source_connection_id
        or operation.target_connection_id != run.target_connection_id
        or operation.source_provider != run.source_provider
        or operation.target_provider != run.target_provider
        or operation.entity_type != run.entity_type
    ):
        raise HTTPException(status_code=409, detail="The operation does not belong to the source/target connection pair recorded by this run.")
    if operation.status != "ready_for_review" or operation.conflict_codes_json:
        raise HTTPException(status_code=409, detail="Only conflict-free ready_for_review operations can enter the approval gate.")
    last_seen = _as_utc(operation.last_seen_at)
    if last_seen is None or _now() - last_seen > SAFETY_FRESHNESS:
        raise HTTPException(status_code=409, detail="The safety check is stale. Run a new safety check before requesting or granting approval.")
    target_schema_hash = (operation.metadata_json or {}).get("target_schema_hash")
    required_hashes = (
        operation.idempotency_key,
        operation.logical_operation_key,
        operation.payload_hash,
        operation.source_snapshot_hash,
        operation.target_snapshot_hash,
        operation.mapping_profile_hash,
        target_schema_hash,
    )
    if any(not value for value in required_hashes):
        raise HTTPException(status_code=409, detail="The operation is missing one or more required approval fingerprints.")

    connections = (await session.scalars(select(IntegrationConnection).where(
        IntegrationConnection.workspace_id == workspace_id,
        IntegrationConnection.id.in_([run.source_connection_id, run.target_connection_id]),
    ))).all()
    by_id = {item.id: item for item in connections}
    source = by_id.get(run.source_connection_id)
    target = by_id.get(run.target_connection_id)
    if source is None or target is None:
        raise HTTPException(status_code=409, detail="A source or target workspace connection is missing.")
    if source.status != "connected" or target.status != "connected":
        raise HTTPException(status_code=409, detail="Both source and target connections must remain verified.")

    preview = await session.get(WorkspaceSyncPayloadPreview, operation.preview_id) if operation.preview_id else None
    if (
        preview is None
        or preview.workspace_id != workspace_id
        or preview.run_id != run.id
        or preview.status != "ready_for_review"
    ):
        raise HTTPException(status_code=409, detail="The operation does not reference a ready destination payload preview.")

    preview_schema_hash = (preview.preview_json or {}).get("target_schema_hash")
    if not _is_sha256(target_schema_hash) or preview_schema_hash != target_schema_hash:
        raise HTTPException(
            status_code=409,
            detail="A valid target schema fingerprint matching the safety preview is required before approval.",
        )

    preview_items = (preview.preview_json or {}).get("items") or []
    candidate = next((
        item for item in preview_items
        if item.get("source_record_id") == operation.source_record_id
        and item.get("target_record_id") == operation.target_record_id
    ), None)
    if candidate is None:
        raise HTTPException(status_code=409, detail="The candidate is not present in its referenced payload preview.")
    if (
        candidate.get("payload_hash") != operation.payload_hash
        or candidate.get("source_snapshot_hash") != operation.source_snapshot_hash
        or candidate.get("target_snapshot_hash") != operation.target_snapshot_hash
        or candidate.get("target_provider_version") != operation.target_provider_version
        or candidate.get("profile_hash") != operation.mapping_profile_hash
        or candidate.get("identity_status") != "matched_exact_sku"
    ):
        raise HTTPException(status_code=409, detail="The preview fingerprints no longer match the operation ledger.")


def _same_snapshot(row: WorkspaceSyncExecutionAuthorization, operation: WorkspaceSyncOperation) -> bool:
    return (
        row.logical_operation_key == operation.logical_operation_key
        and row.idempotency_key == operation.idempotency_key
        and row.payload_hash == operation.payload_hash
        and row.source_snapshot_hash == operation.source_snapshot_hash
        and row.target_snapshot_hash == operation.target_snapshot_hash
        and row.target_provider_version == operation.target_provider_version
        and row.target_schema_hash == (operation.metadata_json or {}).get("target_schema_hash")
        and row.write_capability_hash == destination_write_capability(
            operation.target_provider, operation.entity_type
        ).policy_hash
        and row.mapping_profile_hash == operation.mapping_profile_hash
    )


@router.post("/runs/{run_id}/operations/{operation_id}/authorization-requests", status_code=201)
async def request_execution_authorization(
    workspace_id: UUID,
    run_id: UUID,
    operation_id: UUID,
    body: AuthorizationRequestBody,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Request separate owner/admin approval for one exact operation snapshot."""
    await _member(workspace_id, identity, session)
    run, operation = await _load_run_and_operation(workspace_id, run_id, operation_id, session)
    await _validate_approval_basis(workspace_id, run, operation, session)

    previous_rows = (await session.scalars(select(WorkspaceSyncExecutionAuthorization).where(
        WorkspaceSyncExecutionAuthorization.workspace_id == workspace_id,
        WorkspaceSyncExecutionAuthorization.operation_id == operation_id,
    ).order_by(WorkspaceSyncExecutionAuthorization.created_at.desc()))).all()
    now = _now()
    for previous in previous_rows:
        if previous.status in {"pending", "approved"}:
            expiry = _as_utc(previous.expires_at)
            if expiry and expiry > now:
                raise HTTPException(status_code=409, detail="An unexpired authorization request or approval already exists for this operation.")
            previous.status = "expired"
            previous.updated_at = now
            session.add(_audit(
                workspace_id=workspace_id,
                authorization_id=previous.id,
                action="expired",
                actor_id=identity.subject,
                note="Authorization expired before a new request was created.",
            ))

    authorization = WorkspaceSyncExecutionAuthorization(
        workspace_id=workspace_id,
        operation_id=operation.id,
        run_id=run.id,
        target_connection_id=run.target_connection_id,
        logical_operation_key=operation.logical_operation_key,
        idempotency_key=operation.idempotency_key,
        payload_hash=operation.payload_hash,
        source_snapshot_hash=operation.source_snapshot_hash,
        target_snapshot_hash=operation.target_snapshot_hash,
        target_provider_version=operation.target_provider_version,
        target_schema_hash=(operation.metadata_json or {}).get("target_schema_hash"),
        write_capability_hash=destination_write_capability(
            operation.target_provider, operation.entity_type
        ).policy_hash,
        mapping_profile_hash=operation.mapping_profile_hash,
        approval_policy_version="two-person-approval-v4-write-capability",
        status="pending",
        requested_by=identity.subject,
        request_reason=body.reason.strip(),
        expires_at=now + REQUEST_TTL,
    )
    session.add(authorization)
    await session.flush()
    session.add(_audit(
        workspace_id=workspace_id,
        authorization_id=authorization.id,
        action="requested",
        actor_id=identity.subject,
        note=body.reason.strip(),
        metadata={
            "operation_id": str(operation.id),
            "idempotency_key": operation.idempotency_key,
            "target_connection_id": str(run.target_connection_id),
            "target_schema_hash": authorization.target_schema_hash,
            "write_capability_hash": authorization.write_capability_hash,
            "provider_writes_authorized": False,
        },
    ))
    session.add(WorkspaceSyncEvent(
        workspace_id=workspace_id,
        run_id=run.id,
        severity="info",
        event_code="SYNC_EXECUTION_APPROVAL_REQUESTED",
        message="A two-person approval request was created for a hash-bound sync operation.",
        source_record_id=operation.source_record_id,
        target_record_id=operation.target_record_id,
        details_json={
            "authorization_id": str(authorization.id),
            "operation_id": str(operation.id),
            "provider_writes_authorized": False,
        },
    ))
    await session.commit()
    await session.refresh(authorization)
    return {
        "authorization": _authorization_view(authorization),
        "message": "Approval requested. A different workspace owner/admin must decide.",
    }


@router.post("/runs/{run_id}/authorizations/{authorization_id}/decision")
async def decide_execution_authorization(
    workspace_id: UUID,
    run_id: UUID,
    authorization_id: UUID,
    body: AuthorizationDecisionBody,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Approve or reject as a different active workspace owner/admin."""
    member = await _member(workspace_id, identity, session)
    _require_admin(member)
    authorization = await session.scalar(select(WorkspaceSyncExecutionAuthorization).where(
        WorkspaceSyncExecutionAuthorization.workspace_id == workspace_id,
        WorkspaceSyncExecutionAuthorization.run_id == run_id,
        WorkspaceSyncExecutionAuthorization.id == authorization_id,
    ))
    if authorization is None:
        raise HTTPException(status_code=404, detail="Execution authorization request was not found.")
    if authorization.status != "pending":
        raise HTTPException(status_code=409, detail="Only pending approval requests can receive a decision.")
    if authorization.requested_by == identity.subject:
        raise HTTPException(status_code=403, detail="Separation of duties requires a different approver from the requester.")

    now = _now()
    if _as_utc(authorization.expires_at) <= now:
        authorization.status = "expired"
        authorization.updated_at = now
        session.add(_audit(
            workspace_id=workspace_id,
            authorization_id=authorization.id,
            action="expired",
            actor_id=identity.subject,
            note="Approval request expired before the decision was made.",
        ))
        await session.commit()
        raise HTTPException(status_code=409, detail="Approval request has expired.")

    run, operation = await _load_run_and_operation(
        workspace_id, run_id, authorization.operation_id, session
    )
    try:
        await _validate_approval_basis(workspace_id, run, operation, session)
    except HTTPException as exc:
        authorization.status = "stale"
        authorization.updated_at = now
        session.add(_audit(
            workspace_id=workspace_id,
            authorization_id=authorization.id,
            action="stale",
            actor_id=identity.subject,
            note="The operation failed approval revalidation.",
            metadata={"reason_code": "APPROVAL_BASIS_REVALIDATION_FAILED"},
        ))
        await session.commit()
        raise HTTPException(status_code=409, detail="Approval blocked because the operation is stale or no longer eligible. Run a new safety check and request approval again.") from exc

    if not _same_snapshot(authorization, operation):
        authorization.status = "stale"
        authorization.updated_at = now
        session.add(_audit(
            workspace_id=workspace_id,
            authorization_id=authorization.id,
            action="stale",
            actor_id=identity.subject,
            note="The operation fingerprint changed after approval was requested.",
        ))
        await session.commit()
        raise HTTPException(status_code=409, detail="Approval blocked because the operation fingerprints changed.")

    authorization.status = "approved" if body.approved else "rejected"
    authorization.decided_by = identity.subject
    authorization.decision_note = body.note.strip()
    authorization.decided_at = now
    authorization.expires_at = now + APPROVAL_TTL if body.approved else now
    authorization.updated_at = now
    session.add(_audit(
        workspace_id=workspace_id,
        authorization_id=authorization.id,
        action="approved" if body.approved else "rejected",
        actor_id=identity.subject,
        note=body.note.strip(),
        metadata={
            "operation_id": str(operation.id),
            "idempotency_key": operation.idempotency_key,
            "approval_ttl_seconds": int(APPROVAL_TTL.total_seconds()) if body.approved else 0,
            "target_schema_hash": authorization.target_schema_hash,
            "write_capability_hash": authorization.write_capability_hash,
            "provider_writes_authorized": False,
        },
    ))
    session.add(WorkspaceSyncEvent(
        workspace_id=workspace_id,
        run_id=run.id,
        severity="info" if body.approved else "warning",
        event_code="SYNC_EXECUTION_APPROVAL_GRANTED" if body.approved else "SYNC_EXECUTION_APPROVAL_REJECTED",
        message=(
            "A separate workspace owner/admin approved the operation snapshot for a future execution gate."
            if body.approved else
            "A workspace owner/admin rejected the operation approval request."
        ),
        source_record_id=operation.source_record_id,
        target_record_id=operation.target_record_id,
        details_json={
            "authorization_id": str(authorization.id),
            "operation_id": str(operation.id),
            "provider_writes_authorized": False,
            "execution_enabled": False,
        },
    ))
    await session.commit()
    await session.refresh(authorization)
    return {
        "authorization": _authorization_view(authorization),
        "message": (
            "Approval gate passed for this exact operation snapshot. Provider writes remain disabled."
            if body.approved else "Approval request rejected."
        ),
    }


@router.post("/runs/{run_id}/authorizations/{authorization_id}/revocation")
async def revoke_execution_authorization(
    workspace_id: UUID,
    run_id: UUID,
    authorization_id: UUID,
    body: AuthorizationRevocationBody,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    member = await _member(workspace_id, identity, session)
    _require_admin(member)
    authorization = await session.scalar(select(WorkspaceSyncExecutionAuthorization).where(
        WorkspaceSyncExecutionAuthorization.workspace_id == workspace_id,
        WorkspaceSyncExecutionAuthorization.run_id == run_id,
        WorkspaceSyncExecutionAuthorization.id == authorization_id,
    ))
    if authorization is None:
        raise HTTPException(status_code=404, detail="Execution authorization request was not found.")
    if authorization.status != "approved":
        raise HTTPException(status_code=409, detail="Only an approved authorization can be revoked.")
    authorization.status = "revoked"
    authorization.updated_at = _now()
    session.add(_audit(
        workspace_id=workspace_id,
        authorization_id=authorization.id,
        action="revoked",
        actor_id=identity.subject,
        note=body.note.strip(),
        metadata={"provider_writes_authorized": False},
    ))
    session.add(WorkspaceSyncEvent(
        workspace_id=workspace_id,
        run_id=authorization.run_id,
        severity="warning",
        event_code="SYNC_EXECUTION_APPROVAL_REVOKED",
        message="A workspace owner/admin revoked the operation approval gate.",
        details_json={
            "authorization_id": str(authorization.id),
            "provider_writes_authorized": False,
        },
    ))
    await session.commit()
    await session.refresh(authorization)
    return {"authorization": _authorization_view(authorization), "message": "Approval gate revoked."}


@router.get("/runs/{run_id}/authorizations")
async def list_execution_authorizations(
    workspace_id: UUID,
    run_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _member(workspace_id, identity, session)
    run = await session.scalar(select(WorkspaceSyncRun).where(
        WorkspaceSyncRun.workspace_id == workspace_id,
        WorkspaceSyncRun.id == run_id,
    ))
    if run is None:
        raise HTTPException(status_code=404, detail="Workspace synchronization run was not found.")
    rows = (await session.scalars(select(WorkspaceSyncExecutionAuthorization).where(
        WorkspaceSyncExecutionAuthorization.workspace_id == workspace_id,
        WorkspaceSyncExecutionAuthorization.run_id == run_id,
    ).order_by(WorkspaceSyncExecutionAuthorization.created_at.desc()))).all()
    return {"items": [_authorization_view(row) for row in rows], "count": len(rows)}


@router.get("/runs/{run_id}/authorizations/{authorization_id}")
async def get_execution_authorization(
    workspace_id: UUID,
    run_id: UUID,
    authorization_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _member(workspace_id, identity, session)
    row = await session.scalar(select(WorkspaceSyncExecutionAuthorization).where(
        WorkspaceSyncExecutionAuthorization.workspace_id == workspace_id,
        WorkspaceSyncExecutionAuthorization.run_id == run_id,
        WorkspaceSyncExecutionAuthorization.id == authorization_id,
    ))
    if row is None:
        raise HTTPException(status_code=404, detail="Execution authorization request was not found.")
    audits = (await session.scalars(select(WorkspaceSyncExecutionAuthorizationAudit).where(
        WorkspaceSyncExecutionAuthorizationAudit.workspace_id == workspace_id,
        WorkspaceSyncExecutionAuthorizationAudit.authorization_id == authorization_id,
    ).order_by(WorkspaceSyncExecutionAuthorizationAudit.created_at.asc()))).all()
    return {
        "authorization": _authorization_view(row),
        "audit": [{
            "id": str(item.id),
            "action": item.action,
            "actor_id": item.actor_id,
            "note": item.note,
            "metadata": item.metadata_json or {},
            "created_at": item.created_at.isoformat() if item.created_at else None,
        } for item in audits],
    }