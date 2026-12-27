"""Live PostgreSQL smoke for Phase 5.13 event-to-preview trigger idempotency."""
import asyncio
from uuid import uuid4

from sqlalchemy import delete, select

from app.database import session_factory
from app.models import (
    IntegrationConnection,
    IntegrationEvent,
    Workspace,
    WorkspaceEventSyncRoute,
    WorkspaceEventSyncTrigger,
)
from app.services.event_sync_routing import enqueue_workspace_event_sync_triggers


async def main():
    if session_factory is None:
        raise RuntimeError("DATABASE_URL is not configured.")
    unique = uuid4().hex
    workspace_id = None
    source_id = None
    target_id = None
    event_id = None
    route_id = None
    trigger_count = 0
    try:
        async with session_factory() as session:
            workspace = Workspace(
                name="Phase 5.13 Live Smoke",
                slug=f"phase513-{unique[:16]}",
            )
            session.add(workspace)
            await session.flush()

            source = IntegrationConnection(
                workspace_id=workspace.id,
                provider="generic_rest",
                external_account_id=f"smoke-source-{unique}",
                status="connected",
                configuration_json={},
            )
            target = IntegrationConnection(
                workspace_id=workspace.id,
                provider="example_ecommerce",
                external_account_id=f"smoke-target-{unique}",
                status="connected",
                configuration_json={},
            )
            session.add_all([source, target])
            await session.flush()

            event = IntegrationEvent(
                event_key=f"phase513-live-{unique}",
                event_type="product.updated",
                source="generic_rest",
                entity_id=f"smoke-product-{unique}",
                payload={"event_type": "product.updated"},
                workspace_id=workspace.id,
                connection_id=source.id,
                provider="generic_rest",
                entity_type="product",
                external_record_id=f"smoke-product-{unique}",
                idempotency_key=unique[:64],
            )
            route = WorkspaceEventSyncRoute(
                workspace_id=workspace.id,
                source_connection_id=source.id,
                target_connection_id=target.id,
                entity_type="product",
                enabled=True,
                mode="preview_only",
                created_by="phase513-live-smoke",
            )
            session.add_all([event, route])
            await session.commit()

            workspace_id = workspace.id
            source_id = source.id
            target_id = target.id
            event_id = event.id
            route_id = route.id
            event_key = event.event_key

        envelope = {
            "workspace_id": str(workspace_id),
            "connection_id": str(source_id),
            "entity_type": "product",
        }
        first = await enqueue_workspace_event_sync_triggers(event_key, envelope)
        second = await enqueue_workspace_event_sync_triggers(event_key, envelope)

        async with session_factory() as session:
            rows = (await session.scalars(select(WorkspaceEventSyncTrigger).where(
                WorkspaceEventSyncTrigger.workspace_id == workspace_id,
                WorkspaceEventSyncTrigger.integration_event_id == event_id,
                WorkspaceEventSyncTrigger.route_id == route_id,
            ))).all()
            trigger_count = len(rows)
            assert first == 1, f"Expected 1 new trigger, got {first}"
            assert second == 0, f"Expected duplicate delivery to add 0 triggers, got {second}"
            assert trigger_count == 1, f"Expected 1 trigger row, got {trigger_count}"
            assert rows[0].status == "queued_for_preview"
            assert rows[0].sync_run_id is None

        print({
            "workspace_event": "PASS",
            "route_match": "PASS",
            "first_delivery_triggers_created": first,
            "duplicate_delivery_triggers_created": second,
            "durable_trigger_rows": trigger_count,
            "trigger_status": "queued_for_preview",
            "provider_writes": 0,
        })
    finally:
        if workspace_id is not None:
            async with session_factory() as session:
                if event_id is not None:
                    await session.execute(delete(WorkspaceEventSyncTrigger).where(
                        WorkspaceEventSyncTrigger.integration_event_id == event_id
                    ))
                    await session.execute(delete(IntegrationEvent).where(
                        IntegrationEvent.id == event_id
                    ))
                if route_id is not None:
                    await session.execute(delete(WorkspaceEventSyncRoute).where(
                        WorkspaceEventSyncRoute.id == route_id
                    ))
                if source_id is not None:
                    await session.execute(delete(IntegrationConnection).where(
                        IntegrationConnection.id == source_id
                    ))
                if target_id is not None:
                    await session.execute(delete(IntegrationConnection).where(
                        IntegrationConnection.id == target_id
                    ))
                await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
                await session.commit()


if __name__ == "__main__":
    asyncio.run(main())