"""Workspace-scoped conflict detection and idempotency checks.

The safety-check endpoints re-read provider data but never invoke a provider
write operation. All results are non-executable review records.
"""
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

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
from app.services.destination_payloads import (
    DESTINATION_CONTRACTS,
    DestinationPayloadError,
    build_destination_payload_preview,
)
from app.services.secret_store import SecretStoreError, get_secret_store
from app.services.sync_planner import (
    build_product_sync_plan,
    build_workspace_mapping_rules,
    map_product_records,
)
from app.services.sync_safety import (
    build_mapping_profile_hash,
    build_operation_keys,
    build_target_snapshot_hash,
    stable_hash,
)
from app.services.workspace_connectors import (
    WorkspaceConnectorError,
    build_workspace_connector,
    fetch_workspace_data,
)

router = APIRouter(
    prefix="/api/v1/workspaces/{workspace_id}/sync",
    tags=["sync-conflict-and-idempotency"],
)


class SafetyCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=50, ge=1, le=50)


async def _member(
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


def _record_id(record: dict[str, Any]) -> str | None:
    for key in ("external_id", "Product", "Material", "id"):
        value = record.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def _rows(response: dict[str, Any]) -> list[dict[str, Any]]:
    data = response.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise WorkspaceConnectorError("Provider response did not contain a product collection.")
    return [item for item in data["items"] if isinstance(item, dict)]


def _product_collection(provider: str) -> str:
    """Return the provider-native read collection for canonical Product v1."""
    return "product" if provider == "woocommerce" else "products"


def _sample_complete(provider: str, response: dict[str, Any]) -> bool:
    data = response.get("data") or {}
    if "has_more" in data:
        return not bool(data.get("has_more"))
    if "has_next_page" in data:
        return not bool(data.get("has_next_page"))
    return False


async def _semantic_rules(
    workspace_id: UUID,
    provider: str,
    session: AsyncSession,
):
    records = (await session.scalars(select(SemanticMappingRuleRecord).where(
        SemanticMappingRuleRecord.workspace_id == workspace_id,
        SemanticMappingRuleRecord.provider == provider,
        SemanticMappingRuleRecord.entity_type == "product",
    ).order_by(SemanticMappingRuleRecord.created_at.asc()))).all()
    return build_workspace_mapping_rules(provider, records)


def _operation_view(row: WorkspaceSyncOperation) -> dict[str, Any]:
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


@router.post("/runs/{run_id}/safety-checks", status_code=201)
async def create_sync_safety_check(
    workspace_id: UUID,
    run_id: UUID,
    body: SafetyCheckRequest,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Compare the latest preview with fresh reads and persist idempotency outcomes."""
    await _member(workspace_id, identity, session)
    run = await session.scalar(select(WorkspaceSyncRun).where(
        WorkspaceSyncRun.workspace_id == workspace_id,
        WorkspaceSyncRun.id == run_id,
    ))
    if run is None:
        raise HTTPException(status_code=404, detail="Workspace synchronization run was not found.")

    preview = await session.scalar(select(WorkspaceSyncPayloadPreview).where(
        WorkspaceSyncPayloadPreview.workspace_id == workspace_id,
        WorkspaceSyncPayloadPreview.run_id == run_id,
    ).order_by(WorkspaceSyncPayloadPreview.created_at.desc()).limit(1))
    if preview is None:
        raise HTTPException(status_code=409, detail="Create a destination payload preview before running safety checks.")

    connections = (await session.scalars(select(IntegrationConnection).where(
        IntegrationConnection.workspace_id == workspace_id,
        IntegrationConnection.id.in_([run.source_connection_id, run.target_connection_id]),
    ))).all()
    by_id = {item.id: item for item in connections}
    source_connection = by_id.get(run.source_connection_id)
    target_connection = by_id.get(run.target_connection_id)
    if source_connection is None or target_connection is None:
        raise HTTPException(status_code=404, detail="A connection associated with this run no longer exists.")
    if source_connection.status != "connected" or target_connection.status != "connected":
        raise HTTPException(status_code=409, detail="Both workspace connections must remain verified before safety checks.")
    if source_connection.provider != run.source_provider or target_connection.provider != run.target_provider:
        raise HTTPException(status_code=409, detail="A connection provider changed since the original sync run.")

    destination_rules = (await session.scalars(select(DestinationMappingRule).where(
        DestinationMappingRule.workspace_id == workspace_id,
        DestinationMappingRule.provider == target_connection.provider,
        DestinationMappingRule.entity_type == "product",
    ).order_by(DestinationMappingRule.created_at.asc()))).all()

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
            source_connection.provider, source_connector,
            _product_collection(source_connection.provider), limit=body.limit,
        )
        target_response = await fetch_workspace_data(
            target_connection.provider, target_connector,
            _product_collection(target_connection.provider), limit=body.limit,
        )
        source_records = _rows(source_response)
        target_records = _rows(target_response)
        source_rules = await _semantic_rules(workspace_id, source_connection.provider, session)
        target_rules = await _semantic_rules(workspace_id, target_connection.provider, session)
        source_complete = _sample_complete(source_connection.provider, source_response)
        target_complete = _sample_complete(target_connection.provider, target_response)
        plan = build_product_sync_plan(
            source_provider=source_connection.provider,
            target_provider=target_connection.provider,
            source_records=source_records,
            target_records=target_records,
            source_rules=source_rules,
            target_rules=target_rules,
            source_sample_complete=source_complete,
            target_sample_complete=target_complete,
        )
        source_mapped = map_product_records(source_connection.provider, source_records, source_rules)
        target_mapped = map_product_records(target_connection.provider, target_records, target_rules)
    except (WorkspaceConnectorError, SecretStoreError) as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Safety check could not refresh provider data ({type(exc).__name__}).",
        ) from None
    except Exception:
        raise HTTPException(status_code=500, detail="Safety check could not be completed.") from None

    source_by_id = {
        _record_id(record): (record, result, sku)
        for record, result, sku in source_mapped
        if _record_id(record) is not None
    }
    target_by_id = {
        _record_id(record): (record, result, sku)
        for record, result, sku in target_mapped
        if _record_id(record) is not None
    }
    plan_by_source = {item.get("source_record_id"): item for item in plan["items"]}
    profile_hash = build_mapping_profile_hash(
        source_provider=source_connection.provider,
        target_provider=target_connection.provider,
        contract_id=DESTINATION_CONTRACTS[target_connection.provider]["contract_id"],
        contract_version=DESTINATION_CONTRACTS[target_connection.provider]["version"],
        source_rules=source_rules,
        target_rules=target_rules,
        destination_rules=destination_rules,
    )

    preview_data = preview.preview_json or {}
    saved_items = list(preview_data.get("items") or []) + list(preview_data.get("review_items") or [])
    operation_results: list[dict[str, Any]] = []
    total_conflicts = 0
    replay_count = 0
    ready_count = 0

    for saved in saved_items:
        source_id = saved.get("source_record_id")
        target_id = saved.get("target_record_id")
        source_entry = source_by_id.get(source_id)
        target_entry = target_by_id.get(target_id)
        current_plan = plan_by_source.get(source_id)
        conflict_codes: list[str] = []
        if saved.get("candidate_status") == "review_required":
            conflict_codes.append("PREVIEW_REQUIRES_HUMAN_REVIEW")

        if not source_complete:
            conflict_codes.append("SOURCE_SAMPLE_INCOMPLETE")
        if not target_complete:
            conflict_codes.append("TARGET_SAMPLE_INCOMPLETE")
        if current_plan is None:
            conflict_codes.append("SOURCE_RECORD_MISSING_OR_UNIDENTIFIED")
        else:
            identity_status = current_plan.get("identity_status")
            if identity_status == "duplicate_source_sku":
                conflict_codes.append("DUPLICATE_SOURCE_SKU")
            elif identity_status == "duplicate_target_sku":
                conflict_codes.append("DUPLICATE_TARGET_SKU")
            elif identity_status != "matched_exact_sku":
                conflict_codes.append("IDENTITY_MATCH_CHANGED")
        if source_entry is None:
            conflict_codes.append("SOURCE_RECORD_NOT_FOUND")
        elif source_entry[1].status != "ready":
            conflict_codes.append("SOURCE_MAPPING_NOT_READY")
        if target_entry is None:
            conflict_codes.append("TARGET_RECORD_NOT_FOUND")
        elif target_entry[1].status != "ready":
            conflict_codes.append("TARGET_MAPPING_NOT_READY")

        baseline_source_hash = saved.get("source_snapshot_hash")
        baseline_target_hash = saved.get("target_snapshot_hash")
        baseline_payload_hash = saved.get("payload_hash")
        baseline_profile_hash = saved.get("profile_hash")
        if not all((baseline_source_hash, baseline_target_hash, baseline_payload_hash, baseline_profile_hash)):
            conflict_codes.append("PREVIEW_BASELINE_UNAVAILABLE")

        current_source_hash = (
            stable_hash(source_entry[1].canonical.model_dump(mode="json"))
            if source_entry and source_entry[1].canonical is not None else stable_hash({"missing": "source"})
        )
        current_target_version = None
        requires_provider_version = target_connection.provider in {"woocommerce", "shopify"}
        if target_entry is not None and target_connection.provider == "woocommerce":
            raw_version = target_entry[0].get("date_modified_gmt") or target_entry[0].get("date_modified")
            current_target_version = raw_version.strip() if isinstance(raw_version, str) else None
        elif target_entry is not None and target_connection.provider == "shopify":
            raw_version = target_entry[0].get("updated_at") or target_entry[0].get("updatedAt")
            current_target_version = raw_version.strip() if isinstance(raw_version, str) else None
        if requires_provider_version:
            saved_target_version = saved.get("target_provider_version")
            if not saved_target_version or not current_target_version:
                conflict_codes.append("TARGET_PROVIDER_VERSION_UNAVAILABLE")
            elif saved_target_version != current_target_version:
                conflict_codes.append("TARGET_PROVIDER_VERSION_CHANGED")
        current_target_hash = (
            build_target_snapshot_hash(
                provider=target_connection.provider,
                canonical_snapshot=target_entry[1].canonical.model_dump(mode="json"),
                provider_version=current_target_version,
            )
            if target_entry and target_entry[1].canonical is not None
            else build_target_snapshot_hash(
                provider=target_connection.provider,
                canonical_snapshot={"missing": "target"},
                provider_version=current_target_version,
            )
        )
        if baseline_source_hash and current_source_hash != baseline_source_hash:
            conflict_codes.append("SOURCE_CHANGED_SINCE_PREVIEW")
        if baseline_target_hash and current_target_hash != baseline_target_hash:
            conflict_codes.append("TARGET_CHANGED_SINCE_PREVIEW")
        if baseline_profile_hash and profile_hash != baseline_profile_hash:
            conflict_codes.append("MAPPING_PROFILE_CHANGED_SINCE_PREVIEW")

        current_payload_hash = stable_hash({"unavailable": True})
        if source_entry is not None and source_entry[1].canonical is not None:
            try:
                current_payload = build_destination_payload_preview(
                    provider=target_connection.provider,
                    canonical=source_entry[1].canonical.model_dump(mode="python"),
                    rules=destination_rules,
                )
                current_payload_hash = stable_hash(current_payload.get("payload") or {})
                if current_payload.get("status") != "ready_for_review":
                    conflict_codes.append("DESTINATION_PAYLOAD_NOT_READY")
            except DestinationPayloadError:
                conflict_codes.append("DESTINATION_PAYLOAD_INVALID")
        else:
            conflict_codes.append("DESTINATION_PAYLOAD_UNAVAILABLE")

        if baseline_payload_hash and current_payload_hash != baseline_payload_hash:
            conflict_codes.append("DESTINATION_PAYLOAD_CHANGED_SINCE_PREVIEW")

        source_key = str(source_id or "")
        target_key = str(target_id or "")
        logical_key, idempotency_key = build_operation_keys(
            workspace_id=str(workspace_id),
            source_connection_id=str(source_connection.id),
            target_connection_id=str(target_connection.id),
            source_provider=source_connection.provider,
            target_provider=target_connection.provider,
            entity_type=run.entity_type,
            source_record_id=source_key,
            target_record_id=target_key,
            payload_hash=current_payload_hash,
            source_snapshot_hash=current_source_hash,
            target_snapshot_hash=current_target_hash,
            mapping_profile_hash=profile_hash,
        )

        previous_rows = (await session.scalars(select(WorkspaceSyncOperation).where(
            WorkspaceSyncOperation.workspace_id == workspace_id,
            WorkspaceSyncOperation.logical_operation_key == logical_key,
        ).order_by(WorkspaceSyncOperation.created_at.asc()))).all()
        same_key = next((row for row in previous_rows if row.idempotency_key == idempotency_key), None)
        if not conflict_codes and previous_rows and same_key is None:
            conflict_codes.append("LOGICAL_OPERATION_CONTENT_CHANGED")

        now = datetime.now(timezone.utc)
        if same_key is not None:
            merged_codes = sorted(set((same_key.conflict_codes_json or []) + conflict_codes))
            same_key.last_seen_run_id = run.id
            same_key.preview_id = preview.id
            same_key.last_seen_at = now
            same_key.target_provider_version = current_target_version
            same_key.seen_count += 1
            same_key.conflict_codes_json = merged_codes
            if merged_codes or same_key.status == "conflict":
                same_key.status = "conflict"
            else:
                same_key.status = "replay_detected"
                replay_count += 1
            operation = same_key
        else:
            status = "conflict" if conflict_codes else "ready_for_review"
            operation = WorkspaceSyncOperation(
                workspace_id=workspace_id,
                run_id=run.id,
                last_seen_run_id=run.id,
                preview_id=preview.id,
                source_connection_id=source_connection.id,
                target_connection_id=target_connection.id,
                source_provider=source_connection.provider,
                target_provider=target_connection.provider,
                entity_type=run.entity_type,
                source_record_id=source_key,
                target_record_id=target_key,
                logical_operation_key=logical_key,
                idempotency_key=idempotency_key,
                payload_hash=current_payload_hash,
                source_snapshot_hash=current_source_hash,
                target_snapshot_hash=current_target_hash,
                target_provider_version=current_target_version,
                mapping_profile_hash=profile_hash,
                status=status,
                conflict_codes_json=sorted(set(conflict_codes)),
                seen_count=1,
                metadata_json={"mode": "safety_check_only", "execution_enabled": False},
                last_seen_at=now,
            )
            session.add(operation)

        if operation.status == "conflict":
            total_conflicts += 1
            session.add(WorkspaceSyncEvent(
                workspace_id=workspace_id,
                run_id=run.id,
                severity="warning",
                event_code="SYNC_CONFLICT_DETECTED",
                message="A sync candidate failed deterministic conflict or idempotency safety checks.",
                source_record_id=source_key or None,
                target_record_id=target_key or None,
                details_json={
                    "operation_key": logical_key,
                    "conflict_codes": operation.conflict_codes_json or [],
                    "writes_performed": 0,
                },
            ))
        elif operation.status == "ready_for_review":
            ready_count += 1
        elif operation.status == "replay_detected":
            replay_count = max(replay_count, 1)

        operation_results.append(_operation_view(operation))

    summary = {
        "run_id": str(run.id),
        "preview_id": str(preview.id),
        "checked_candidates": len(saved_items),
        "ready_for_review": ready_count,
        "replay_detected": replay_count,
        "conflicts": total_conflicts,
        "source_sample_complete": source_complete,
        "target_sample_complete": target_complete,
        "mapping_profile_hash": profile_hash,
        "execution_enabled": False,
        "writes_performed": 0,
        "notice": (
            "Safety checks only. A ready result is a review candidate, not write authorization. "
            "No provider write endpoint was called."
        ),
    }
    session.add(WorkspaceSyncEvent(
        workspace_id=workspace_id,
        run_id=run.id,
        severity="warning" if total_conflicts else "info",
        event_code="SYNC_SAFETY_CHECK_COMPLETED",
        message="Deterministic conflict and idempotency check completed without provider writes.",
        details_json={
            "preview_id": str(preview.id),
            "checked_candidates": len(saved_items),
            "ready_for_review": ready_count,
            "replay_detected": replay_count,
            "conflicts": total_conflicts,
            "writes_performed": 0,
        },
    ))
    await session.commit()
    return {"summary": summary, "operations": operation_results}


async def _run_operations(
    workspace_id: UUID,
    run_id: UUID,
    identity: AuthenticatedIdentity,
    session: AsyncSession,
) -> list[WorkspaceSyncOperation]:
    await _member(workspace_id, identity, session)
    run = await session.scalar(select(WorkspaceSyncRun).where(
        WorkspaceSyncRun.workspace_id == workspace_id,
        WorkspaceSyncRun.id == run_id,
    ))
    if run is None:
        raise HTTPException(status_code=404, detail="Workspace synchronization run was not found.")
    return (await session.scalars(select(WorkspaceSyncOperation).where(
        WorkspaceSyncOperation.workspace_id == workspace_id,
        or_(
            WorkspaceSyncOperation.run_id == run_id,
            WorkspaceSyncOperation.last_seen_run_id == run_id,
        ),
    ).order_by(WorkspaceSyncOperation.last_seen_at.desc()))).all()


@router.get("/runs/{run_id}/operations")
async def list_sync_operations(
    workspace_id: UUID,
    run_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    rows = await _run_operations(workspace_id, run_id, identity, session)
    return {"items": [_operation_view(row) for row in rows], "count": len(rows)}


@router.get("/runs/{run_id}/conflicts")
async def list_sync_conflicts(
    workspace_id: UUID,
    run_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    rows = await _run_operations(workspace_id, run_id, identity, session)
    conflicts = [row for row in rows if row.status == "conflict" or row.conflict_codes_json]
    return {"items": [_operation_view(row) for row in conflicts], "count": len(conflicts)}
