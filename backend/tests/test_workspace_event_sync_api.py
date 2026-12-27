import httpx
import pytest
from uuid import uuid4

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import event_sync as event_sync_api
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.core.errors import install_safe_validation_error_handler
from app.models import (
    Base,
    IntegrationConnection,
    IntegrationEvent,
    Workspace,
    WorkspaceEventSyncRoute,
    WorkspaceEventSyncTrigger,
    WorkspaceMember,
    WorkspaceSyncRun,
)


@pytest.mark.asyncio
async def test_event_sync_route_admin_controls_and_trigger_plan_replay(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        workspace = Workspace(name="Preview Route Test", slug="preview-route-test")
        session.add(workspace)
        await session.flush()
        source = IntegrationConnection(
            workspace_id=workspace.id, provider="example_ecommerce",
            external_account_id="source-shop", status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
        )
        target = IntegrationConnection(
            workspace_id=workspace.id, provider="example_ecommerce",
            external_account_id="target-example_ecommerce", status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
        )
        member = WorkspaceMember(
            workspace_id=workspace.id, identity_provider="issuer",
            external_user_id="owner", role="owner", status="active",
        )
        session.add_all([source, target, member])
        await session.flush()
        event = IntegrationEvent(
            event_key="preview-route-event", event_type="product.updated",
            source="example_ecommerce", entity_id="product-9", payload={},
            workspace_id=workspace.id, connection_id=source.id,
            provider="example_ecommerce", entity_type="product", external_record_id="product-9",
        )
        session.add(event)
        run = WorkspaceSyncRun(
            workspace_id=workspace.id,
            source_connection_id=source.id,
            target_connection_id=target.id,
            source_provider="example_ecommerce",
            target_provider="example_erp",
            correlation_id=uuid4().hex,
            requested_by="owner",
        )
        session.add(run)
        await session.flush()
        route = WorkspaceEventSyncRoute(
            workspace_id=workspace.id,
            source_connection_id=source.id,
            target_connection_id=target.id,
            entity_type="product",
            enabled=True,
            mode="preview_only",
            created_by="owner",
        )
        session.add(route)
        await session.flush()
        trigger = WorkspaceEventSyncTrigger(
            workspace_id=workspace.id,
            integration_event_id=event.id,
            route_id=route.id,
            status="queued_for_preview",
        )
        session.add(trigger)
        await session.commit()
        workspace_id = workspace.id
        source_id = source.id
        target_id = target.id
        event_id = event.id
        run_id = run.id
        trigger_id = trigger.id

    async def override_db():
        async with factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="owner", issuer="issuer")

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(event_sync_api.router)
    app.dependency_overrides[event_sync_api.get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    calls = []

    async def fake_create_sync_plan(workspace, body, identity, session):
        calls.append((workspace, body.source_connection_id, body.target_connection_id))
        return {
            "run": {"id": str(run_id), "status": "plan_ready", "mode": "preview_only"},
            "plan": {"mode": "preview_only", "writes_performed": 0},
        }

    from app.api import sync_orchestration
    monkeypatch.setattr(sync_orchestration, "create_sync_plan", fake_create_sync_plan)

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            create_url = f"/api/v1/workspaces/{workspace_id}/event-sync-routes"
            payload = {
                "source_connection_id": str(source_id),
                "target_connection_id": str(target_id),
                "entity_type": "product",
                "enabled": True,
            }
            created = await client.post(create_url, json=payload)
            assert created.status_code == 201, created.text
            assert created.json()["route"]["mode"] == "preview_only"
            assert created.json()["created"] is False  # Existing identical route was returned.

            listed = await client.get(create_url)
            assert listed.status_code == 200
            assert listed.json()["count"] == 1

            trigger_url = (
                f"/api/v1/workspaces/{workspace_id}/events/{event_id}/"
                f"sync-triggers/{trigger_id}/plan"
            )
            planned = await client.post(trigger_url)
            assert planned.status_code == 202, planned.text
            assert planned.json()["trigger"]["status"] == "plan_created"
            assert planned.json()["run"]["id"] == str(run_id)
            assert planned.json()["notice"].startswith("The event produced a read-only")

            replay = await client.post(trigger_url)
            assert replay.status_code == 202, replay.text
            assert replay.json()["replayed"] is True
            assert len(calls) == 1

            disable = await client.put(
                f"{create_url}/{created.json()['route']['id']}",
                json={"enabled": False},
            )
            assert disable.status_code == 200
            assert disable.json()["route"]["enabled"] is False

        async with factory() as session:
            persisted = await session.get(WorkspaceEventSyncTrigger, trigger_id)
            assert persisted.status == "plan_created"
            assert persisted.sync_run_id == run_id
            assert persisted.attempts == 1
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()



@pytest.mark.asyncio
async def test_contact_event_route_uses_universal_contact_sync_plan(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        workspace = Workspace(name="Contact Route API", slug="contact-route-api")
        session.add(workspace)
        await session.flush()
        source = IntegrationConnection(
            workspace_id=workspace.id, provider="example_crm_source",
            external_account_id="portal-100", status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
        )
        target = IntegrationConnection(
            workspace_id=workspace.id, provider="example_erp",
            external_account_id="erp.example.com", status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
        )
        member = WorkspaceMember(
            workspace_id=workspace.id, identity_provider="issuer",
            external_user_id="owner", role="owner", status="active",
        )
        session.add_all([source, target, member])
        await session.commit()
        workspace_id = workspace.id
        source_id = source.id
        target_id = target.id

    async def override_db():
        async with factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="owner", issuer="issuer")

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(event_sync_api.router)
    app.dependency_overrides[event_sync_api.get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    calls = []

    async def fake_create_sync_plan(workspace, body, identity, session):
        calls.append(body.entity_type)
        async with factory() as db:
            run = await db.scalar(select(WorkspaceSyncRun).where(
                WorkspaceSyncRun.workspace_id == workspace_id,
            ))
            return {
                "run": {
                    "id": str(run.id),
                    "status": "needs_review",
                    "mode": "preview_only",
                    "summary": {"identity_candidates_matched": 1},
                },
                "plan": {
                    "entity_type": body.entity_type,
                    "mode": "preview_only",
                    "writes_performed": 0,
                    "execution_enabled": False,
                },
            }

    from app.api import sync_orchestration
    monkeypatch.setattr(sync_orchestration, "create_sync_plan", fake_create_sync_plan)

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            route_url = f"/api/v1/workspaces/{workspace_id}/event-sync-routes"
            created = await client.post(route_url, json={
                "source_connection_id": str(source_id),
                "target_connection_id": str(target_id),
                "entity_type": "contact",
                "enabled": True,
            })
            assert created.status_code == 201, created.text
            route = created.json()["route"]
            assert route["entity_type"] == "contact"
            assert route["mode"] == "preview_only"

            unsupported = await client.post(route_url, json={
                "source_connection_id": str(source_id),
                "target_connection_id": str(target_id),
                "entity_type": "employee",
                "enabled": True,
            })
            assert unsupported.status_code == 409

            async with factory() as session:
                event = IntegrationEvent(
                    event_key="example_crm_source-contact-event",
                    event_type="contact.updated",
                    source="example_crm_source",
                    entity_id="hs-contact-10",
                    payload={},
                    workspace_id=workspace_id,
                    connection_id=source_id,
                    provider="example_crm_source",
                    entity_type="contact",
                    external_record_id="hs-contact-10",
                )
                run = WorkspaceSyncRun(
                    workspace_id=workspace_id,
                    source_connection_id=source_id,
                    target_connection_id=target_id,
                    source_provider="example_crm_source",
                    target_provider="example_erp",
                    correlation_id=uuid4().hex,
                    requested_by="owner",
                )
                session.add_all([event, run])
                await session.flush()
                trigger = WorkspaceEventSyncTrigger(
                    workspace_id=workspace_id,
                    integration_event_id=event.id,
                    route_id=__import__("uuid").UUID(route["id"]),
                    status="queued_for_preview",
                )
                session.add(trigger)
                await session.commit()
                event_id = event.id
                trigger_id = trigger.id

            plan_url = (
                f"/api/v1/workspaces/{workspace_id}/events/{event_id}/"
                f"sync-triggers/{trigger_id}/plan"
            )
            planned = await client.post(plan_url)
            assert planned.status_code == 202, planned.text
            assert planned.json()["trigger"]["status"] == "needs_review"
            assert planned.json()["plan"]["entity_type"] == "contact"
            assert planned.json()["plan"]["writes_performed"] == 0
            assert calls == ["contact"]
        async with factory() as session:
            trigger = await session.get(WorkspaceEventSyncTrigger, trigger_id)
            assert trigger.status == "needs_review"
            assert trigger.sync_run_id is not None
            assert trigger.attempts == 1
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()