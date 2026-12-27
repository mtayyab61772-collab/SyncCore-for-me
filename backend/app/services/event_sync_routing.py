"""Idempotent routing of normalized workspace events to sync-preview triggers.

This service creates durable planning intents only. It never reads or writes an
external provider and never enables a connection's sync_enabled flag.
"""
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.database import session_factory
from app.models import (
    IntegrationConnection,
    IntegrationEvent,
    WorkspaceEventSyncRoute,
    WorkspaceEventSyncTrigger,
)
from app.services.provider_entity_capabilities import UNIVERSAL_SYNC_READ_MAP


async def enqueue_workspace_event_sync_triggers(event_key: str, envelope: dict) -> int:
    """Create one durable trigger for each enabled, valid route matching an event.

    A trigger is unique per (integration event, route), so broker redelivery
    cannot create duplicate planning intents. Unsupported entities and
    connections fail closed and are left in the ordinary event history.
    """
    if session_factory is None:
        return 0

    try:
        workspace_id = UUID(str(envelope.get("workspace_id")))
        source_connection_id = UUID(str(envelope.get("connection_id")))
    except (TypeError, ValueError, AttributeError):
        return 0

    entity_type = str(envelope.get("entity_type") or "").strip().lower()
    if not any(entity_type in entities for entities in UNIVERSAL_SYNC_READ_MAP.values()):
        return 0

    async with session_factory() as session:
        event = await session.scalar(
            select(IntegrationEvent).where(
                IntegrationEvent.event_key == event_key,
                IntegrationEvent.workspace_id == workspace_id,
                IntegrationEvent.connection_id == source_connection_id,
                IntegrationEvent.entity_type == entity_type,
            )
        )
        if event is None:
            return 0

        source = await session.scalar(
            select(IntegrationConnection).where(
                IntegrationConnection.id == source_connection_id,
                IntegrationConnection.workspace_id == workspace_id,
                IntegrationConnection.status == "connected",
            )
        )
        if source is None or entity_type not in UNIVERSAL_SYNC_READ_MAP.get(source.provider, {}):
            return 0

        routes = (
            await session.scalars(
                select(WorkspaceEventSyncRoute).where(
                    WorkspaceEventSyncRoute.workspace_id == workspace_id,
                    WorkspaceEventSyncRoute.source_connection_id == source_connection_id,
                    WorkspaceEventSyncRoute.entity_type == entity_type,
                    WorkspaceEventSyncRoute.enabled.is_(True),
                    WorkspaceEventSyncRoute.mode == "preview_only",
                )
            )
        ).all()
        if not routes:
            return 0

        target_ids = [route.target_connection_id for route in routes]
        targets = (
            await session.scalars(
                select(IntegrationConnection).where(
                    IntegrationConnection.workspace_id == workspace_id,
                    IntegrationConnection.id.in_(target_ids),
                    IntegrationConnection.status == "connected",
                )
            )
        ).all()
        connected_target_ids = {
            target.id for target in targets
            if entity_type in UNIVERSAL_SYNC_READ_MAP.get(target.provider, {})
        }

        event_id = event.id
        created = 0
        for route in routes:
            if route.target_connection_id not in connected_target_ids:
                continue
            existing = await session.scalar(
                select(WorkspaceEventSyncTrigger.id).where(
                    WorkspaceEventSyncTrigger.integration_event_id == event.id,
                    WorkspaceEventSyncTrigger.route_id == route.id,
                )
            )
            if existing is not None:
                continue
            session.add(
                WorkspaceEventSyncTrigger(
                    workspace_id=workspace_id,
                    integration_event_id=event.id,
                    route_id=route.id,
                    status="queued_for_preview",
                )
            )
            created += 1

        if created:
            try:
                await session.commit()
            except IntegrityError:
                # A concurrent redelivery may have inserted the same event/route
                # pair. Roll back rather than weakening the unique idempotency key.
                await session.rollback()
                async with session_factory() as verify_session:
                    count = await verify_session.scalar(
                        select(WorkspaceEventSyncTrigger.id).where(
                            WorkspaceEventSyncTrigger.integration_event_id == event_id
                        )
                    )
                    return 1 if count is not None else 0
        return created