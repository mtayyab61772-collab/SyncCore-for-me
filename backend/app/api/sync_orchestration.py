"""Workspace-scoped synchronization planning and run history.

Phase 5.1 is a read-only orchestration slice. It plans and audits deterministic
product matching; it does not execute destination writes or enable auto-sync.
"""
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.sap_s4hana import SAPAPIError
from app.connectors.shopify import ShopifyAPIError
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.database import get_db_session
from app.models import (
    IntegrationConnection,
    SemanticMappingRuleRecord,
    WorkspaceMember,
    WorkspaceSyncEvent,
    WorkspaceSyncRun,
)
from app.services.credential_resolver import resolve_connection_credentials
from app.services.secret_store import SecretStoreError, get_secret_store
from app.services.sync_planner import build_product_sync_plan, build_workspace_mapping_rules
from app.services.workspace_connectors import (
    WorkspaceConnectorError,
    build_workspace_connector,
    fetch_workspace_data,
)

router = APIRouter(
    prefix="/api/v1/workspaces/{workspace_id}/sync",
    tags=["workspace-sync-orchestration"],
)


class SyncPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_connection_id: UUID
    target_connection_id: UUID
    entity_type: Literal["product"] = "product"
    limit: int = Field(default=50, ge=1, le=50)


async def _workspace_member(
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


def _run_view(run: WorkspaceSyncRun) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "workspace_id": str(run.workspace_id),
        "source_connection_id": str(run.source_connection_id),
        "target_connection_id": str(run.target_connection_id),
        "source_provider": run.source_provider,
        "target_provider": run.target_provider,
        "entity_type": run.entity_type,
        "mode": run.mode,
        "status": run.status,
        "policy_version": run.policy_version,
        "correlation_id": run.correlation_id,
        "requested_by": run.requested_by,
        "source_records": run.source_records,
        "target_records": run.target_records,
        "source_ready_records": run.source_ready_records,
        "target_ready_records": run.target_ready_records,
        "exact_sku_matches": run.exact_sku_matches,
        "records_needing_review": run.records_needing_review,
        "summary": run.summary_json or {},
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "writes_performed": 0,
        "execution_enabled": False,
    }


def _event_view(event: WorkspaceSyncEvent) -> dict[str, Any]:
    return {
        "id": str(event.id),
        "severity": event.severity,
        "event_code": event.event_code,
        "message": event.message,
        "source_record_id": event.source_record_id,
        "target_record_id": event.target_record_id,
        "details": event.details_json or {},
        "created_at": event.created_at.isoformat() if event.created_at else None,
    }


def _records_from_response(response: dict[str, Any]) -> list[dict[str, Any]]:
    data = response.get("data")
    if not isinstance(data, dict):
        raise WorkspaceConnectorError("The provider returned an unexpected collection shape.")
    records = data.get("items")
    if not isinstance(records, list):
        raise WorkspaceConnectorError("The provider collection did not contain an item list.")
    return [item for item in records if isinstance(item, dict)]


def _sample_is_complete(provider: str, data_response: dict[str, Any]) -> bool:
    data = data_response.get("data") or {}
    if provider == "shopify":
        return not bool(data.get("has_next_page"))
    if provider == "sap_s4hana":
        return not bool((data.get("pagination") or {}).get("next_page_available"))
    return False


async def _load_mapping_rules(
    workspace_id: UUID,
    provider: str,
    session: AsyncSession,
):
    rows = (await session.scalars(select(SemanticMappingRuleRecord).where(
        SemanticMappingRuleRecord.workspace_id == workspace_id,
        SemanticMappingRuleRecord.provider == provider,
        SemanticMappingRuleRecord.entity_type == "product",
    ).order_by(SemanticMappingRuleRecord.created_at.asc()))).all()
    return build_workspace_mapping_rules(provider, rows)


async def _fail_run(
    run: WorkspaceSyncRun,
    session: AsyncSession,
    *,
    status: str,
    code: str,
    message: str,
    http_status: int,
) -> None:
    now = datetime.now(timezone.utc)
    run.status = status
    run.finished_at = now
    run.summary_json = {
        "error_code": code,
        "http_status": http_status,
        "message": message,
        "writes_performed": 0,
    }
    session.add(WorkspaceSyncEvent(
        workspace_id=run.workspace_id,
        run_id=run.id,
        severity="error",
        event_code=code,
        message=message,
        details_json={"http_status": http_status},
    ))
    await session.commit()


@router.post("/plans", status_code=201)
async def create_sync_plan(
    workspace_id: UUID,
    body: SyncPlanRequest,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Read both verified connections and persist a workspace-scoped plan."""
    await _workspace_member(workspace_id, identity, session)

    if body.source_connection_id == body.target_connection_id:
        raise HTTPException(status_code=422, detail="Source and target connections must be different.")

    connections = (await session.scalars(select(IntegrationConnection).where(
        IntegrationConnection.workspace_id == workspace_id,
        IntegrationConnection.id.in_([
            body.source_connection_id,
            body.target_connection_id,
        ]),
    ))).all()
    by_id = {item.id: item for item in connections}
    source_connection = by_id.get(body.source_connection_id)
    target_connection = by_id.get(body.target_connection_id)
    if source_connection is None or target_connection is None:
        raise HTTPException(status_code=404, detail="One or both workspace connections were not found.")

    supported = {"shopify", "sap_s4hana"}
    for label, connection in (("Source", source_connection), ("Target", target_connection)):
        if connection.provider not in supported:
            raise HTTPException(
                status_code=409,
                detail=f"{label} connector is not enabled for workspace-aware planning yet.",
            )
        if connection.status != "connected":
            raise HTTPException(
                status_code=409,
                detail=f"{label} connection must be verified before planning.",
            )

    started = datetime.now(timezone.utc)
    run = WorkspaceSyncRun(
        workspace_id=workspace_id,
        source_connection_id=source_connection.id,
        target_connection_id=target_connection.id,
        source_provider=source_connection.provider,
        target_provider=target_connection.provider,
        entity_type=body.entity_type,
        mode="preview_only",
        status="planning",
        policy_version="product-sync-plan-v1",
        correlation_id=uuid4().hex,
        requested_by=identity.subject,
        started_at=started,
        summary_json={"notice": "Planning has started. External writes are disabled."},
    )
    session.add(run)
    try:
        await session.commit()
        await session.refresh(run)
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=503, detail="A synchronization plan could not be initialized.") from None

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
            body.entity_type,
            limit=body.limit,
        )
        target_response = await fetch_workspace_data(
            target_connection.provider,
            target_connector,
            body.entity_type,
            limit=body.limit,
        )
        source_records = _records_from_response(source_response)
        target_records = _records_from_response(target_response)

        source_rules = await _load_mapping_rules(workspace_id, source_connection.provider, session)
        target_rules = await _load_mapping_rules(workspace_id, target_connection.provider, session)

        plan = build_product_sync_plan(
            source_provider=source_connection.provider,
            target_provider=target_connection.provider,
            source_records=source_records,
            target_records=target_records,
            source_rules=source_rules,
            target_rules=target_rules,
            source_sample_complete=_sample_is_complete(source_connection.provider, source_response),
            target_sample_complete=_sample_is_complete(target_connection.provider, target_response),
        )

        summary = dict(plan["summary"])
        now = datetime.now(timezone.utc)
        run.status = plan["status"]
        run.source_records = summary["source_records"]
        run.target_records = summary["target_records"]
        run.source_ready_records = summary["source_ready_records"]
        run.target_ready_records = summary["target_ready_records"]
        run.exact_sku_matches = summary["exact_sku_matches"]
        run.records_needing_review = summary["records_needing_review"]
        run.finished_at = now
        run.summary_json = {
            **summary,
            "identity_policy": plan["identity_policy"],
            "source_rule_ids": plan["source"]["rule_ids"],
            "target_rule_ids": plan["target"]["rule_ids"],
            "source_sample_complete": plan["source"]["sample_complete"],
            "target_sample_complete": plan["target"]["sample_complete"],
            "writes_performed": 0,
            "execution_enabled": False,
        }

        for item in plan["items"]:
            matched = item["identity_status"] == "matched_exact_sku"
            session.add(WorkspaceSyncEvent(
                workspace_id=workspace_id,
                run_id=run.id,
                severity="info" if matched and not item["requires_human_review"] else "warning",
                event_code="EXACT_SKU_MATCH_CANDIDATE" if matched else "RECORD_REQUIRES_REVIEW",
                message=(
                    "Exact canonical SKU match found; human approval is still required before any future write."
                    if matched else
                    "No safe automatic synchronization match was established for this source record."
                ),
                source_record_id=item["source_record_id"],
                target_record_id=item["target_record_id"],
                details_json={
                    "identity_status": item["identity_status"],
                    "matched_by": item["matched_by"],
                    "source_mapping_status": item["source_mapping_status"],
                    "target_mapping_status": item["target_mapping_status"],
                    "issue_codes": item["issue_codes"],
                    "requires_human_review": item["requires_human_review"],
                },
            ))
        session.add(WorkspaceSyncEvent(
            workspace_id=workspace_id,
            run_id=run.id,
            severity="info",
            event_code="SYNC_PLAN_CREATED",
            message="Read-only synchronization plan generated; no destination writes were attempted.",
            details_json={
                "identity_policy": plan["identity_policy"],
                "source_records": summary["source_records"],
                "target_records": summary["target_records"],
                "exact_sku_matches": summary["exact_sku_matches"],
                "records_needing_review": summary["records_needing_review"],
            },
        ))
        await session.commit()
        await session.refresh(run)
        return {
            "run": _run_view(run),
            "plan": plan,
        }
    except HTTPException as exc:
        await _fail_run(
            run, session, status="blocked", code="SYNC_PLAN_BLOCKED",
            message="The plan could not read one of its workspace connections. Check credentials and connector status.",
            http_status=exc.status_code,
        )
        raise
    except (WorkspaceConnectorError, ShopifyAPIError, SAPAPIError, SecretStoreError) as exc:
        await _fail_run(
            run, session, status="failed", code="PROVIDER_READ_OR_MAPPING_FAILED",
            message=f"The provider read or mapping step failed ({type(exc).__name__}).",
            http_status=502,
        )
        raise HTTPException(
            status_code=502,
            detail="The read-only synchronization plan failed during provider access or mapping.",
        ) from None
    except Exception:
        await _fail_run(
            run, session, status="failed", code="SYNC_PLAN_INTERNAL_ERROR",
            message="The synchronization planner encountered an internal error.",
            http_status=500,
        )
        raise HTTPException(
            status_code=500,
            detail="The synchronization plan could not be completed.",
        ) from None


@router.get("/runs")
async def list_workspace_sync_runs(
    workspace_id: UUID,
    limit: int = Query(default=50, ge=1, le=200),
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _workspace_member(workspace_id, identity, session)
    rows = (await session.scalars(select(WorkspaceSyncRun).where(
        WorkspaceSyncRun.workspace_id == workspace_id
    ).order_by(WorkspaceSyncRun.created_at.desc()).limit(limit))).all()
    return {"items": [_run_view(row) for row in rows], "count": len(rows)}


@router.get("/runs/{run_id}")
async def get_workspace_sync_run(
    workspace_id: UUID,
    run_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _workspace_member(workspace_id, identity, session)
    run = await session.scalar(select(WorkspaceSyncRun).where(
        WorkspaceSyncRun.workspace_id == workspace_id,
        WorkspaceSyncRun.id == run_id,
    ))
    if run is None:
        raise HTTPException(status_code=404, detail="Workspace synchronization run was not found.")
    events = (await session.scalars(select(WorkspaceSyncEvent).where(
        WorkspaceSyncEvent.workspace_id == workspace_id,
        WorkspaceSyncEvent.run_id == run_id,
    ).order_by(WorkspaceSyncEvent.created_at.asc()))).all()
    return {"run": _run_view(run), "events": [_event_view(event) for event in events]}