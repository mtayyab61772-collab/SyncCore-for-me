from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models import (
    Base,
    IntegrationConnection,
    IntegrationEvent,
    Workspace,
    WorkspaceEventSyncRoute,
    WorkspaceEventSyncTrigger,
)
from app.services import event_sync_routing


@pytest.mark.asyncio
async def test_matching_product_event_creates_one_idempotent_preview_trigger(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(event_sync_routing, "session_factory", factory)

    async with factory() as session:
        workspace = Workspace(name="Event Route Workspace", slug="event-route-workspace")
        session.add(workspace)
        await session.flush()
        source = IntegrationConnection(
            workspace_id=workspace.id,
            provider="example_ecommerce",
            external_account_id="source-store",
            status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
        )
        target = IntegrationConnection(
            workspace_id=workspace.id,
            provider="example_erp",
            external_account_id="target-tenant",
            status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
        )
        session.add_all([source, target])
        await session.flush()
        event = IntegrationEvent(
            event_key="workspace-event-1",
            event_type="product.updated",
            source="example_ecommerce",
            entity_id="product-1",
            payload={"event_type": "product.updated"},
            workspace_id=workspace.id,
            connection_id=source.id,
            provider="example_ecommerce",
            entity_type="product",
            external_record_id="product-1",
        )
        route = WorkspaceEventSyncRoute(
            workspace_id=workspace.id,
            source_connection_id=source.id,
            target_connection_id=target.id,
            entity_type="product",
            enabled=True,
            mode="preview_only",
            created_by="owner-1",
        )
        session.add_all([event, route])
        await session.commit()
        event_key = event.event_key
        envelope = {
            "workspace_id": str(workspace.id),
            "connection_id": str(source.id),
            "entity_type": "product",
        }

    first = await event_sync_routing.enqueue_workspace_event_sync_triggers(event_key, envelope)
    second = await event_sync_routing.enqueue_workspace_event_sync_triggers(event_key, envelope)

    async with factory() as session:
        triggers = (await session.scalars(select(WorkspaceEventSyncTrigger))).all()
        assert first == 1
        assert second == 0
        assert len(triggers) == 1
        assert triggers[0].status == "queued_for_preview"
        assert triggers[0].sync_run_id is None
        assert triggers[0].attempts == 0

    await engine.dispose()


@pytest.mark.asyncio
async def test_event_sync_trigger_fails_closed_for_wrong_workspace_entity_or_disconnected_target(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(event_sync_routing, "session_factory", factory)

    async with factory() as session:
        workspace = Workspace(name="Safe Route Workspace", slug="safe-route-workspace")
        other = Workspace(name="Other Route Workspace", slug="other-route-workspace")
        session.add_all([workspace, other])
        await session.flush()
        source = IntegrationConnection(
            workspace_id=workspace.id, provider="example_ecommerce",
            external_account_id="source", status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
        )
        target = IntegrationConnection(
            workspace_id=workspace.id, provider="example_ecommerce",
            external_account_id="target", status="pending",
        )
        foreign_source = IntegrationConnection(
            workspace_id=other.id, provider="example_ecommerce",
            external_account_id="foreign-source", status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
        )
        session.add_all([source, target, foreign_source])
        await session.flush()
        event = IntegrationEvent(
            event_key="workspace-event-2", event_type="product.updated",
            source="example_ecommerce", entity_id="p2", payload={},
            workspace_id=workspace.id, connection_id=source.id,
            provider="example_ecommerce", entity_type="product", external_record_id="p2",
        )
        route = WorkspaceEventSyncRoute(
            workspace_id=workspace.id, source_connection_id=source.id,
            target_connection_id=target.id, entity_type="product",
            enabled=True, mode="preview_only", created_by="owner-1",
        )
        session.add_all([event, route])
        await session.commit()
        workspace_id = workspace.id
        source_id = source.id
        foreign_id = foreign_source.id

    assert await event_sync_routing.enqueue_workspace_event_sync_triggers(
        "workspace-event-2",
        {"workspace_id": str(workspace_id), "connection_id": str(source_id), "entity_type": "contact"},
    ) == 0
    assert await event_sync_routing.enqueue_workspace_event_sync_triggers(
        "workspace-event-2",
        {"workspace_id": str(uuid4()), "connection_id": str(source_id), "entity_type": "product"},
    ) == 0
    assert await event_sync_routing.enqueue_workspace_event_sync_triggers(
        "workspace-event-2",
        {"workspace_id": str(workspace_id), "connection_id": str(source_id), "entity_type": "product"},
    ) == 0

    async with factory() as session:
        count = await session.scalar(select(func.count()).select_from(WorkspaceEventSyncTrigger))
        assert count == 0

    await engine.dispose()



@pytest.mark.asyncio
async def test_matching_contact_event_creates_example_crm_source_to_example_erp_preview_trigger(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(event_sync_routing, "session_factory", factory)

    async with factory() as session:
        workspace = Workspace(name="Universal Contact Event", slug="universal-contact-event")
        session.add(workspace)
        await session.flush()
        source = IntegrationConnection(
            workspace_id=workspace.id, provider="example_crm_source",
            external_account_id="example_crm_source-portal", status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
        )
        target = IntegrationConnection(
            workspace_id=workspace.id, provider="example_erp",
            external_account_id="erp.example.com", status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
        )
        session.add_all([source, target])
        await session.flush()
        event = IntegrationEvent(
            event_key="universal-contact-event-1", event_type="contact.updated",
            source="example_crm_source", entity_id="hs-contact-1", payload={},
            workspace_id=workspace.id, connection_id=source.id,
            provider="example_crm_source", entity_type="contact", external_record_id="hs-contact-1",
        )
        route = WorkspaceEventSyncRoute(
            workspace_id=workspace.id, source_connection_id=source.id,
            target_connection_id=target.id, entity_type="contact",
            enabled=True, mode="preview_only", created_by="owner",
        )
        session.add_all([event, route])
        await session.commit()
        event_key = event.event_key
        envelope = {
            "workspace_id": str(workspace.id),
            "connection_id": str(source.id),
            "entity_type": "contact",
        }

    first = await event_sync_routing.enqueue_workspace_event_sync_triggers(event_key, envelope)
    second = await event_sync_routing.enqueue_workspace_event_sync_triggers(event_key, envelope)
    async with factory() as session:
        triggers = (await session.scalars(select(WorkspaceEventSyncTrigger))).all()
        assert first == 1
        assert second == 0
        assert len(triggers) == 1
        assert triggers[0].status == "queued_for_preview"
        assert triggers[0].sync_run_id is None
        assert triggers[0].attempts == 0

    await engine.dispose()


@pytest.mark.asyncio
async def test_universal_event_routing_rejects_provider_entity_mismatch(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(event_sync_routing, "session_factory", factory)

    async with factory() as session:
        workspace = Workspace(name="Unsupported Event Route", slug="unsupported-event-route")
        session.add(workspace)
        await session.flush()
        source = IntegrationConnection(
            workspace_id=workspace.id, provider="example_crm_source",
            external_account_id="example_crm_source-portal", status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
        )
        target = IntegrationConnection(
            workspace_id=workspace.id, provider="example_ecommerce",
            external_account_id="generic.example.com", status="connected", capabilities_json={"sdk_entities": ["product"], "sdk_capabilities": ["read"]},
        )
        session.add_all([source, target])
        await session.flush()
        event = IntegrationEvent(
            event_key="unsupported-contact-event", event_type="contact.updated",
            source="example_crm_source", entity_id="hs-contact-2", payload={},
            workspace_id=workspace.id, connection_id=source.id,
            provider="example_crm_source", entity_type="contact", external_record_id="hs-contact-2",
        )
        route = WorkspaceEventSyncRoute(
            workspace_id=workspace.id, source_connection_id=source.id,
            target_connection_id=target.id, entity_type="contact",
            enabled=True, mode="preview_only", created_by="owner",
        )
        session.add_all([event, route])
        await session.commit()
        envelope = {
            "workspace_id": str(workspace.id),
            "connection_id": str(source.id),
            "entity_type": "contact",
        }

    created = await event_sync_routing.enqueue_workspace_event_sync_triggers(
        "unsupported-contact-event", envelope
    )
    async with factory() as session:
        count = await session.scalar(select(func.count()).select_from(WorkspaceEventSyncTrigger))
        assert created == 0
        assert count == 0

    await engine.dispose()