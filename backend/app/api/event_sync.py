"""Workspace-managed, preview-only routing from normalized events to sync plans."""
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
    IntegrationEvent,
    WorkspaceEventSyncRoute,
    WorkspaceEventSyncTrigger,
    WorkspaceMember,
    WorkspaceSyncRun,
)
from app.semantic_mapping.entity_catalog import DEFAULT_ENTITY_REGISTRY
from app.services.provider_entity_capabilities import UNIVERSAL_SYNC_READ_MAP

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}", tags=["workspace-event-sync"])


class EventSyncRouteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_connection_id: UUID
    target_connection_id: UUID
    entity_type: str = Field(default="product", min_length=1, max_length=40)
    enabled: bool = True


class EventSyncRouteUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


async def _member(workspace_id: UUID, identity: AuthenticatedIdentity, session: AsyncSession) -> WorkspaceMember:
    member = await session.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.identity_provider == identity.issuer,
        WorkspaceMember.external_user_id == identity.subject,
        WorkspaceMember.status == "active",
    ))
    if member is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    return member


def _require_admin(member: WorkspaceMember) -> None:
    if member.role not in {"owner", "admin"}:
        raise HTTPException(status_code=403, detail="Workspace owner or admin permission is required.")


def _route_view(route: WorkspaceEventSyncRoute) -> dict[str, Any]:
    return {
        "id": str(route.id),
        "workspace_id": str(route.workspace_id),
        "source_connection_id": str(route.source_connection_id),
        "target_connection_id": str(route.target_connection_id),
        "entity_type": route.entity_type,
        "enabled": bool(route.enabled),
        "mode": "preview_only",
        "created_at": route.created_at.isoformat() if route.created_at else None,
        "updated_at": route.updated_at.isoformat() if route.updated_at else None,
    }


def _trigger_view(trigger: WorkspaceEventSyncTrigger, event: IntegrationEvent, route: WorkspaceEventSyncRoute) -> dict[str, Any]:
    return {
        "id": str(trigger.id),
        "event_id": str(trigger.integration_event_id),
        "event_key": event.event_key,
        "event_type": event.event_type,
        "entity_type": event.entity_type,
        "external_record_id": event.external_record_id,
        "route_id": str(route.id),
        "target_connection_id": str(route.target_connection_id),
        "status": trigger.status,
        "sync_run_id": str(trigger.sync_run_id) if trigger.sync_run_id else None,
        "attempts": trigger.attempts,
        "last_error": trigger.last_error,
        "created_at": trigger.created_at.isoformat() if trigger.created_at else None,
    }


async def _load_route_connections(
    workspace_id: UUID,
    route: WorkspaceEventSyncRoute,
    session: AsyncSession,
) -> tuple[IntegrationConnection, IntegrationConnection]:
    rows = (await session.scalars(select(IntegrationConnection).where(
        IntegrationConnection.workspace_id == workspace_id,
        IntegrationConnection.id.in_([route.source_connection_id, route.target_connection_id]),
    ))).all()
    by_id = {row.id: row for row in rows}
    source = by_id.get(route.source_connection_id)
    target = by_id.get(route.target_connection_id)
    if source is None or target is None:
        raise HTTPException(status_code=409, detail="The route's source or target connection no longer exists.")
    if source.status != "connected" or target.status != "connected":
        raise HTTPException(status_code=409, detail="Both route connections must remain verified and connected.")
    if (
        route.entity_type not in UNIVERSAL_SYNC_READ_MAP.get(source.provider, {})
        or route.entity_type not in UNIVERSAL_SYNC_READ_MAP.get(target.provider, {})
    ):
        raise HTTPException(
            status_code=409,
            detail="Both route providers must expose the configured canonical entity for read-only planning.",
        )
    if source.id == target.id:
        raise HTTPException(status_code=409, detail="A route cannot use the same connection as source and target.")
    return source, target


@router.get("/event-sync-routes")
async def list_event_sync_routes(
    workspace_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _member(workspace_id, identity, session)
    rows = (await session.scalars(select(WorkspaceEventSyncRoute).where(
        WorkspaceEventSyncRoute.workspace_id == workspace_id,
    ).order_by(WorkspaceEventSyncRoute.created_at.desc()))).all()
    return {"items": [_route_view(row) for row in rows], "count": len(rows),
            "notice": "Routes generate read-only canonical-entity sync previews only. They never authorize provider writes."}


@router.post("/event-sync-routes", status_code=201)
async def create_event_sync_route(
    workspace_id: UUID,
    body: EventSyncRouteCreate,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    member = await _member(workspace_id, identity, session)
    _require_admin(member)
    if body.source_connection_id == body.target_connection_id:
        raise HTTPException(status_code=422, detail="Source and target connections must be different.")

    rows = (await session.scalars(select(IntegrationConnection).where(
        IntegrationConnection.workspace_id == workspace_id,
        IntegrationConnection.id.in_([body.source_connection_id, body.target_connection_id]),
    ))).all()
    by_id = {row.id: row for row in rows}
    source = by_id.get(body.source_connection_id)
    target = by_id.get(body.target_connection_id)
    if source is None or target is None:
        raise HTTPException(status_code=404, detail="One or both workspace connections were not found.")
    if source.status != "connected" or target.status != "connected":
        raise HTTPException(status_code=409, detail="Verify both workspace connections before creating a route.")
    entity_type = body.entity_type.strip().lower()
    try:
        DEFAULT_ENTITY_REGISTRY.get(entity_type)
    except KeyError:
        raise HTTPException(status_code=422, detail="Unknown canonical entity type.") from None
    if (
        entity_type not in UNIVERSAL_SYNC_READ_MAP.get(source.provider, {})
        or entity_type not in UNIVERSAL_SYNC_READ_MAP.get(target.provider, {})
    ):
        raise HTTPException(
            status_code=409,
            detail="Both selected providers must expose the chosen canonical entity for read-only event planning.",
        )

    existing = await session.scalar(select(WorkspaceEventSyncRoute).where(
        WorkspaceEventSyncRoute.workspace_id == workspace_id,
        WorkspaceEventSyncRoute.source_connection_id == source.id,
        WorkspaceEventSyncRoute.target_connection_id == target.id,
        WorkspaceEventSyncRoute.entity_type == entity_type,
    ))
    if existing is not None:
        return {"route": _route_view(existing), "created": False, "replayed": True}

    route = WorkspaceEventSyncRoute(
        workspace_id=workspace_id,
        source_connection_id=source.id,
        target_connection_id=target.id,
        entity_type=entity_type,
        enabled=body.enabled,
        mode="preview_only",
        created_by=identity.subject,
    )
    session.add(route)
    await session.commit()
    await session.refresh(route)
    return {"route": _route_view(route), "created": True, "replayed": False}


@router.put("/event-sync-routes/{route_id}")
async def update_event_sync_route(
    workspace_id: UUID,
    route_id: UUID,
    body: EventSyncRouteUpdate,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    member = await _member(workspace_id, identity, session)
    _require_admin(member)
    route = await session.scalar(select(WorkspaceEventSyncRoute).where(
        WorkspaceEventSyncRoute.workspace_id == workspace_id,
        WorkspaceEventSyncRoute.id == route_id,
    ))
    if route is None:
        raise HTTPException(status_code=404, detail="Workspace event sync route was not found.")
    if body.enabled:
        await _load_route_connections(workspace_id, route, session)
    route.enabled = body.enabled
    route.updated_by = identity.subject
    await session.commit()
    await session.refresh(route)
    return {"route": _route_view(route)}


@router.get("/events/{event_id}/sync-triggers")
async def list_event_sync_triggers(
    workspace_id: UUID,
    event_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _member(workspace_id, identity, session)
    event = await session.scalar(select(IntegrationEvent).where(
        IntegrationEvent.id == event_id,
        IntegrationEvent.workspace_id == workspace_id,
    ))
    if event is None:
        raise HTTPException(status_code=404, detail="Workspace event was not found.")
    rows = (await session.scalars(select(WorkspaceEventSyncTrigger).where(
        WorkspaceEventSyncTrigger.workspace_id == workspace_id,
        WorkspaceEventSyncTrigger.integration_event_id == event.id,
    ).order_by(WorkspaceEventSyncTrigger.created_at.asc()))).all()
    items = []
    for trigger in rows:
        route = await session.scalar(select(WorkspaceEventSyncRoute).where(
            WorkspaceEventSyncRoute.workspace_id == workspace_id,
            WorkspaceEventSyncRoute.id == trigger.route_id,
        ))
        if route is not None:
            items.append(_trigger_view(trigger, event, route))
    return {"event_id": str(event.id), "items": items, "count": len(items)}


@router.post("/events/{event_id}/sync-triggers/{trigger_id}/plan", status_code=202)
async def create_event_trigger_sync_plan(
    workspace_id: UUID,
    event_id: UUID,
    trigger_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Turn a routed event into the existing read-only catalogue sync plan."""
    await _member(workspace_id, identity, session)
    event = await session.scalar(select(IntegrationEvent).where(
        IntegrationEvent.id == event_id,
        IntegrationEvent.workspace_id == workspace_id,
    ))
    trigger = await session.scalar(select(WorkspaceEventSyncTrigger).where(
        WorkspaceEventSyncTrigger.id == trigger_id,
        WorkspaceEventSyncTrigger.workspace_id == workspace_id,
        WorkspaceEventSyncTrigger.integration_event_id == event_id,
    ).with_for_update())
    if event is None or trigger is None:
        raise HTTPException(status_code=404, detail="Workspace event sync trigger was not found.")
    if trigger.sync_run_id is not None:
        run = await session.scalar(select(WorkspaceSyncRun).where(
            WorkspaceSyncRun.workspace_id == workspace_id,
            WorkspaceSyncRun.id == trigger.sync_run_id,
        ))
        return {
            "trigger": _trigger_view(
                trigger,
                event,
                await session.scalar(select(WorkspaceEventSyncRoute).where(
                    WorkspaceEventSyncRoute.id == trigger.route_id,
                    WorkspaceEventSyncRoute.workspace_id == workspace_id,
                )),
            ),
            "run": {
                "id": str(run.id), "status": run.status, "mode": run.mode,
                "summary": run.summary_json or {}, "writes_performed": 0,
            } if run else None,
            "replayed": True,
        }
    if trigger.status == "planning":
        raise HTTPException(status_code=409, detail="A sync preview is already being generated for this trigger.")
    if trigger.status not in {"queued_for_preview", "failed", "blocked"}:
        raise HTTPException(status_code=409, detail="This trigger is not eligible for another preview attempt.")

    route = await session.scalar(select(WorkspaceEventSyncRoute).where(
        WorkspaceEventSyncRoute.workspace_id == workspace_id,
        WorkspaceEventSyncRoute.id == trigger.route_id,
    ))
    if route is None or not route.enabled:
        raise HTTPException(status_code=409, detail="The event sync route is missing or disabled.")
    if event.connection_id != route.source_connection_id or event.entity_type != route.entity_type:
        raise HTTPException(status_code=409, detail="The event no longer matches the configured route.")
    source, target = await _load_route_connections(workspace_id, route, session)

    trigger.status = "planning"
    trigger.attempts += 1
    trigger.last_error = None
    await session.commit()

    try:
        # Reuse the same verified, bounded, read-only planner as manual sync plans.
        from app.api.sync_orchestration import SyncPlanRequest, create_sync_plan

        result = await create_sync_plan(
            workspace_id,
            SyncPlanRequest(
                source_connection_id=source.id,
                target_connection_id=target.id,
                entity_type=route.entity_type,
                limit=50,
            ),
            identity,
            session,
        )
        run_id = UUID(result["run"]["id"])
        trigger.sync_run_id = run_id
        trigger.status = "plan_created" if result["run"]["status"] == "plan_ready" else "needs_review"
        await session.commit()
        await session.refresh(trigger)
        return {
            "trigger": _trigger_view(trigger, event, route),
            **result,
            "replayed": False,
            "notice": "The event produced a read-only catalogue preview. Destination business records were not changed.",
        }
    except HTTPException as exc:
        trigger.status = "blocked" if exc.status_code < 500 else "failed"
        trigger.last_error = f"SYNC_PLAN_HTTP_{exc.status_code}"
        await session.commit()
        raise
    except Exception:
        trigger.status = "failed"
        trigger.last_error = "SYNC_PLAN_INTERNAL_ERROR"
        await session.commit()
        raise HTTPException(status_code=500, detail="The event sync preview could not be completed.") from None