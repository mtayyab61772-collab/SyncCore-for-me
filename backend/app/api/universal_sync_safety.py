"""Universal snapshot-bound safety checks for canonical multi-entity plans.

This endpoint persists preview and operation fingerprints using the existing
workspace safety ledger. Universal candidates remain non-executable.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.universal_destination_payloads import UniversalTargetSchema
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.database import get_db_session
from app.models import (
    DestinationMappingRule,
    IntegrationConnection,
    SemanticMappingRuleRecord,
    WorkspaceMember,
    WorkspaceSyncEvent,
    WorkspaceSyncOperation,
    WorkspaceSyncPayloadPreview,
    WorkspaceSyncRun,
)
from app.services.credential_resolver import resolve_connection_credentials
from app.services.provider_entity_capabilities import connection_supports_sync_read
from app.services.secret_store import SecretStoreError, get_secret_store
from app.services.sync_safety import build_operation_keys
from app.services.universal_sync_safety import build_universal_safety_candidates
from app.services.workspace_connectors import (
    WorkspaceConnectorError,
    build_workspace_connector,
    fetch_workspace_data,
)

router = APIRouter(
    prefix="/api/v1/workspaces/{workspace_id}/sync",
    tags=["universal-sync-safety"],
)


class UniversalSafetyCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=50, ge=1, le=50)
    target_schema: UniversalTargetSchema


async def _active_member(
    workspace_id: UUID,
    identity: AuthenticatedIdentity,
    session: AsyncSession,
) -> WorkspaceMember:
    member = await session.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.identity_provider == identity.issuer,
        WorkspaceMember.external_user_id == identity.subject,
        WorkspaceMember.status == "active",
    ))
    if member is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    return member


def _read_entity(connection: IntegrationConnection, entity_type: str) -> str:
    return entity_type if connection_supports_sync_read(connection, entity_type) else ""


def _records(response: dict[str, Any]) -> list[dict[str, Any]]:
    data = response.get("data")
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise WorkspaceConnectorError("Provider did not return a bounded entity collection.")
    return [item for item in items if isinstance(item, dict)]


def _sample_complete(provider: str, response: dict[str, Any]) -> bool:
    data = response.get("data") or {}
    if "has_more" in data:
        return not bool(data.get("has_more"))
    return False


async def _semantic_rules(
    workspace_id: UUID,
    provider: str,
    entity_type: str,
    session: AsyncSession,
) -> list[SemanticMappingRuleRecord]:
    rows = (await session.scalars(select(SemanticMappingRuleRecord).where(
        SemanticMappingRuleRecord.workspace_id == workspace_id,
        SemanticMappingRuleRecord.provider == provider,
        SemanticMappingRuleRecord.entity_type == entity_type,
    ).order_by(
        SemanticMappingRuleRecord.source_path.asc(),
        SemanticMappingRuleRecord.version.desc(),
        SemanticMappingRuleRecord.created_at.desc(),
    ))).all()
    latest_by_source: dict[str, SemanticMappingRuleRecord] = {}
    for row in rows:
        latest_by_source.setdefault(row.source_path, row)
    return list(latest_by_source.values())


def _operation_view(row: WorkspaceSyncOperation) -> dict[str, Any]:
    """Serialize a universal safety-ledger operation without provider coupling."""
    return {
        "id": str(row.id),
        "run_id": str(row.run_id),
        "last_seen_run_id": str(row.last_seen_run_id),
        "preview_id": str(row.preview_id) if row.preview_id else None,
        "source_provider": row.source_provider,
        "target_provider": row.target_provider,
        "entity_type": row.entity_type,
        "source_record_id": row.source_record_id,
        "target_record_id": row.target_record_id,
        "logical_operation_key": row.logical_operation_key,
        "idempotency_key": row.idempotency_key,
        "payload_hash": row.payload_hash,
        "source_snapshot_hash": row.source_snapshot_hash,
        "target_snapshot_hash": row.target_snapshot_hash,
        "target_provider_version": row.target_provider_version,
        "mapping_profile_hash": row.mapping_profile_hash,
        "status": row.status,
        "conflict_codes": row.conflict_codes_json or [],
        "seen_count": row.seen_count,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "last_seen_at": row.last_seen_at.isoformat() if row.last_seen_at else None,
        "execution_enabled": False,
        "writes_performed": 0,
    }



@router.post("/runs/{run_id}/universal-safety-checks", status_code=201)
async def create_universal_sync_safety_check(
    workspace_id: UUID,
    run_id: UUID,
    body: UniversalSafetyCheckRequest,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Refresh both sides and persist review-only universal operation fingerprints."""
    await _active_member(workspace_id, identity, session)
    run = await session.scalar(select(WorkspaceSyncRun).where(
        WorkspaceSyncRun.workspace_id == workspace_id,
        WorkspaceSyncRun.id == run_id,
    ))
    if run is None:
        raise HTTPException(status_code=404, detail="Workspace synchronization run was not found.")

    source_connection = await session.scalar(select(IntegrationConnection).where(
        IntegrationConnection.workspace_id == workspace_id,
        IntegrationConnection.id == run.source_connection_id,
    ))
    target_connection = await session.scalar(select(IntegrationConnection).where(
        IntegrationConnection.workspace_id == workspace_id,
        IntegrationConnection.id == run.target_connection_id,
    ))
    if source_connection is None or target_connection is None:
        raise HTTPException(status_code=404, detail="A connection associated with this run no longer exists.")
    if (
        source_connection.status != "connected"
        or target_connection.status != "connected"
        or source_connection.provider != run.source_provider
        or target_connection.provider != run.target_provider
    ):
        raise HTTPException(status_code=409, detail="Both original workspace connections must remain verified and unchanged.")

    entity_type = run.entity_type.strip().lower()
    source_entity = _read_entity(source_connection, entity_type)
    target_entity = _read_entity(target_connection, entity_type)
    if not source_entity or not target_entity:
        raise HTTPException(
            status_code=409,
            detail="Both original providers must expose the selected canonical entity for universal safety checks.",
        )
    if body.target_schema.entity_type not in {None, entity_type}:
        raise HTTPException(status_code=422, detail="Target schema entity_type does not match the sync run.")

    try:
        secret_store = get_secret_store()
        source_credentials = await resolve_connection_credentials(
            workspace_id=workspace_id,
            connection_id=source_connection.id,
            identity=identity,
            session=session,
            secret_store=secret_store,
        )
        target_credentials = await resolve_connection_credentials(
            workspace_id=workspace_id,
            connection_id=target_connection.id,
            identity=identity,
            session=session,
            secret_store=secret_store,
        )
        source_connector = build_workspace_connector(source_connection, source_credentials)
        target_connector = build_workspace_connector(target_connection, target_credentials)
        source_response = await fetch_workspace_data(
            source_connection.provider,
            source_connector,
            source_entity,
            limit=body.limit,
        )
        target_response = await fetch_workspace_data(
            target_connection.provider,
            target_connector,
            target_entity,
            limit=body.limit,
        )
        source_records = _records(source_response)
        target_records = _records(target_response)
    except HTTPException:
        raise
    except (WorkspaceConnectorError, SecretStoreError, OSError, ValueError) as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Universal safety check could not refresh provider data ({type(exc).__name__}).",
        ) from None
    except Exception:
        raise HTTPException(status_code=502, detail="Universal safety check could not refresh provider data.") from None

    source_rules = await _semantic_rules(workspace_id, source_connection.provider, entity_type, session)
    target_rules = await _semantic_rules(workspace_id, target_connection.provider, entity_type, session)
    destination_rules = (await session.scalars(select(DestinationMappingRule).where(
        DestinationMappingRule.workspace_id == workspace_id,
        DestinationMappingRule.provider == target_connection.provider,
        DestinationMappingRule.entity_type == entity_type,
    ).order_by(
        DestinationMappingRule.target_path.asc(),
        DestinationMappingRule.version.desc(),
        DestinationMappingRule.created_at.desc(),
    ))).all()

    target_schema = body.target_schema.model_dump(mode="json")
    try:
        preview = build_universal_safety_candidates(
            workspace_id=str(workspace_id),
            source_connection_id=str(source_connection.id),
            target_connection_id=str(target_connection.id),
            entity_type=entity_type,
            source_provider=source_connection.provider,
            target_provider=target_connection.provider,
            source_records=source_records,
            target_records=target_records,
            source_rules=source_rules,
            target_rules=target_rules,
            destination_rules=list(destination_rules),
            target_schema=target_schema,
            source_sample_complete=_sample_complete(source_connection.provider, source_response),
            target_sample_complete=_sample_complete(target_connection.provider, target_response),
        )
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=f"Universal safety preview is invalid ({type(exc).__name__}).") from None

    preview_json = {
        "mode": preview["mode"],
        "entity_type": entity_type,
        "identity_policy": preview["identity_policy"],
        "identity_fields": preview["identity_fields"],
        "target_schema_hash": preview["target_schema_hash"],
        "mapping_profile_hash": preview["mapping_profile_hash"],
        "summary": preview["summary"],
        "items": preview["items"],
        "execution_enabled": False,
        "writes_performed": 0,
    }
    schema_fingerprint = preview["target_schema_hash"][:24]
    contract_id = f"universal.{entity_type}.{schema_fingerprint}"[:100]
    preview_record = WorkspaceSyncPayloadPreview(
        workspace_id=workspace_id,
        run_id=run.id,
        target_provider=target_connection.provider,
        contract_id=contract_id,
        preview_hash=preview["mapping_profile_hash"],
        status="needs_review",
        candidate_count=len(preview["items"]),
        ready_count=0,
        preview_json=preview_json,
        created_by=identity.subject,
    )
    session.add(preview_record)
    await session.flush()

    operation_rows: list[WorkspaceSyncOperation] = []
    conflict_count = 0
    for item in preview["items"]:
        logical_key = item["logical_operation_key"]
        idempotency_key = item["idempotency_key"]
        conflicts = list(item["conflict_codes"])
        previous_rows = (await session.scalars(select(WorkspaceSyncOperation).where(
            WorkspaceSyncOperation.workspace_id == workspace_id,
            WorkspaceSyncOperation.logical_operation_key == logical_key,
        ).order_by(WorkspaceSyncOperation.created_at.asc()))).all()
        same_key = next((row for row in previous_rows if row.idempotency_key == idempotency_key), None)
        if not conflicts and previous_rows and same_key is None:
            conflicts.append("LOGICAL_OPERATION_CONTENT_CHANGED")

        now = datetime.now(timezone.utc)
        if same_key is not None:
            merged_conflicts = sorted(set((same_key.conflict_codes_json or []) + conflicts))
            same_key.last_seen_run_id = run.id
            same_key.preview_id = preview_record.id
            same_key.last_seen_at = now
            same_key.target_provider_version = item["target_provider_version"]
            same_key.seen_count += 1
            same_key.conflict_codes_json = merged_conflicts
            same_key.status = "conflict" if merged_conflicts else "replay_detected"
            operation = same_key
        else:
            if previous_rows:
                conflicts.append("LOGICAL_OPERATION_CONTENT_CHANGED")
            operation = WorkspaceSyncOperation(
                workspace_id=workspace_id,
                run_id=run.id,
                last_seen_run_id=run.id,
                preview_id=preview_record.id,
                source_connection_id=source_connection.id,
                target_connection_id=target_connection.id,
                source_provider=source_connection.provider,
                target_provider=target_connection.provider,
                entity_type=entity_type,
                source_record_id=item["source_record_id"] or "",
                target_record_id=item["target_record_id"] or "",
                logical_operation_key=logical_key,
                idempotency_key=idempotency_key,
                payload_hash=item["payload_hash"],
                source_snapshot_hash=item["source_snapshot_hash"],
                target_snapshot_hash=item["target_snapshot_hash"],
                target_provider_version=item["target_provider_version"],
                mapping_profile_hash=item["profile_hash"],
                status="conflict",
                conflict_codes_json=sorted(set(conflicts)),
                seen_count=1,
                metadata_json={
                    "mode": "universal_safety_check_only",
                    "identity_status": item["identity_status"],
                    "target_schema_hash": preview["target_schema_hash"],
                    "execution_enabled": False,
                    "writes_performed": 0,
                },
                last_seen_at=now,
            )
            session.add(operation)
        session.add(WorkspaceSyncEvent(
            workspace_id=workspace_id,
            run_id=run.id,
            severity="warning",
            event_code="UNIVERSAL_SYNC_CANDIDATE_REVIEW_ONLY",
            message="Universal candidate fingerprints were refreshed; provider execution remains blocked.",
            source_record_id=item["source_record_id"],
            target_record_id=item["target_record_id"],
            details_json={
                "operation_key": logical_key,
                "conflict_codes": sorted(set(conflicts)),
                "identity_status": item["identity_status"],
                "writes_performed": 0,
                "execution_enabled": False,
            },
        ))
        conflict_count += 1
        operation_rows.append(operation)

    await session.flush()
    operation_results = [_operation_view(operation) for operation in operation_rows]

    summary = {
        "run_id": str(run.id),
        "preview_id": str(preview_record.id),
        "entity_type": entity_type,
        "checked_candidates": len(operation_results),
        "review_only": len(operation_results),
        "conflicts": conflict_count,
        "source_sample_complete": preview["source"]["sample_complete"],
        "target_sample_complete": preview["target"]["sample_complete"],
        "target_schema_hash": preview["target_schema_hash"],
        "mapping_profile_hash": preview["mapping_profile_hash"],
        "execution_enabled": False,
        "writes_performed": 0,
        "notice": preview["notice"],
    }
    run.status = "needs_review"
    session.add(WorkspaceSyncEvent(
        workspace_id=workspace_id,
        run_id=run.id,
        severity="warning" if conflict_count else "info",
        event_code="UNIVERSAL_SYNC_SAFETY_CHECK_COMPLETED",
        message="Universal snapshot and mapping safety fingerprints were persisted in review-only mode.",
        details_json={
            "preview_id": str(preview_record.id),
            "checked_candidates": len(operation_results),
            "conflicts": conflict_count,
            "target_schema_hash": preview["target_schema_hash"],
            "execution_enabled": False,
            "writes_performed": 0,
        },
    ))
    await session.commit()
    return {
        "summary": summary,
        "preview_id": str(preview_record.id),
        "preview": preview_json,
        "operations": operation_results,
    }