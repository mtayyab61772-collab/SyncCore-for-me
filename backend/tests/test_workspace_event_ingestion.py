from uuid import UUID

import pytest
import httpx
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import workspaces as workspace_api
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.core.errors import install_safe_validation_error_handler
from app.models import (
    Base,
    IntegrationConnection,
    IntegrationEvent,
    IntegrationEventOutbox,
    Workspace,
    WorkspaceMember,
)


@pytest.mark.asyncio
async def test_workspace_event_is_tenant_scoped_and_idempotently_enqueued():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        workspace = Workspace(name="Alpha Workspace", slug="alpha-workspace")
        session.add(workspace)
        await session.flush()
        integration = IntegrationConnection(
            workspace_id=workspace.id,
            provider="example_crm",
            external_account_id="alpha-crm",
            status="connected",
            configuration_json={},
        )
        session.add(integration)
        session.add(WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="alpha-owner",
            role="owner",
            status="active",
        ))
        await session.commit()
        workspace_id, connection_id = workspace.id, integration.id

    async def override_db():
        async with factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="alpha-owner", issuer="test-issuer")

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(workspace_api.router)
    app.dependency_overrides[workspace_api.get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    event = {
        "event_id": "crm-event-100",
        "entity_type": "contact",
        "external_record_id": "contact-100",
        "event_type": "contact.updated",
        "source_version": "revision-7",
        "schema_version": "2",
        "trace_id": "trace-alpha-100",
        "payload": {"email": "customer@example.com", "status": "active"},
    }
    url = f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/events"

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            first = await client.post(url, json=event)
            assert first.status_code == 202, first.text
            first_data = first.json()
            assert first_data["accepted"] is True
            assert first_data["duplicate"] is False
            assert first_data["route"] == "record"
            assert first_data["delivery"] == "durably_queued_for_publish"

            second = await client.post(url, json=event)
            assert second.status_code == 202, second.text
            second_data = second.json()
            assert second_data["duplicate"] is True
            assert second_data["event_record_id"] == first_data["event_record_id"]

            changed = {**event, "payload": {"email": "changed@example.com"}}
            conflict = await client.post(url, json=changed)
            assert conflict.status_code == 409

        async with factory() as session:
            rows = (await session.scalars(select(IntegrationEvent))).all()
            outbox_rows = (await session.scalars(select(IntegrationEventOutbox))).all()
            assert len(rows) == 1
            assert len(outbox_rows) == 1
            row = rows[0]
            delivery = outbox_rows[0]
            assert row.workspace_id == workspace_id
            assert row.connection_id == connection_id
            assert row.provider == "example_crm"
            assert row.entity_type == "contact"
            assert row.external_record_id == "contact-100"
            assert row.source_version == "revision-7"
            assert row.trace_id == "trace-alpha-100"
            assert row.idempotency_key == first_data["idempotency_key"]
            assert row.event_key == delivery.event_key
            assert delivery.workspace_id == workspace_id
            assert delivery.connection_id == connection_id
            assert delivery.provider == "example_crm"
            assert delivery.entity_type == "contact"
            assert delivery.idempotency_key == row.idempotency_key
            assert delivery.payload["_synccore_event_key"] == row.event_key
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_workspace_event_cannot_reference_connection_from_another_workspace():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        workspace_a = Workspace(name="Workspace A", slug="workspace-a")
        workspace_b = Workspace(name="Workspace B", slug="workspace-b")
        session.add_all([workspace_a, workspace_b])
        await session.flush()
        foreign_connection = IntegrationConnection(
            workspace_id=workspace_b.id,
            provider="example_crm",
            external_account_id="foreign-crm",
            status="connected",
        )
        session.add(foreign_connection)
        session.add(WorkspaceMember(
            workspace_id=workspace_a.id,
            identity_provider="test-issuer",
            external_user_id="user-a",
            role="owner",
            status="active",
        ))
        await session.commit()
        workspace_id, connection_id = workspace_a.id, foreign_connection.id

    async def override_db():
        async with factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="user-a", issuer="test-issuer")

    app = FastAPI()
    app.include_router(workspace_api.router)
    app.dependency_overrides[workspace_api.get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity
    event = {
        "event_id": "foreign-event",
        "entity_type": "contact",
        "external_record_id": "contact-1",
        "event_type": "contact.updated",
        "payload": {"name": "Not tenant A"},
    }
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post(
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/events",
                json=event,
            )
            assert response.status_code == 404
        async with factory() as session:
            assert await session.scalar(select(func.count()).select_from(IntegrationEvent)) == 0
            assert await session.scalar(select(func.count()).select_from(IntegrationEventOutbox)) == 0
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_workspace_event_requires_verified_connection_and_matching_entity_type():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        workspace = Workspace(name="Pending Workspace", slug="pending-workspace")
        session.add(workspace)
        await session.flush()
        integration = IntegrationConnection(
            workspace_id=workspace.id,
            provider="example_crm",
            external_account_id="pending-crm",
            status="credentials_stored_unverified",
        )
        session.add(integration)
        session.add(WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="owner",
            role="owner",
            status="active",
        ))
        await session.commit()
        workspace_id, connection_id = workspace.id, integration.id

    async def override_db():
        async with factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="owner", issuer="test-issuer")

    app = FastAPI()
    app.include_router(workspace_api.router)
    app.dependency_overrides[workspace_api.get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity
    base_event = {
        "event_id": "pending-event",
        "entity_type": "contact",
        "external_record_id": "contact-1",
        "event_type": "contact.updated",
        "payload": {"name": "Pending"},
    }
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            url = f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/events"
            unverified = await client.post(url, json=base_event)
            assert unverified.status_code == 409

            async with factory() as session:
                saved_connection = await session.get(IntegrationConnection, connection_id)
                saved_connection.status = "connected"
                await session.commit()

            mismatch = await client.post(url, json={**base_event, "event_type": "company.updated"})
            assert mismatch.status_code == 422
        async with factory() as session:
            assert await session.scalar(select(func.count()).select_from(IntegrationEvent)) == 0
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_workspace_event_history_and_manual_recovery_are_tenant_scoped():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        workspace = Workspace(name="Recovery Workspace", slug="recovery-workspace")
        session.add(workspace)
        await session.flush()
        integration = IntegrationConnection(
            workspace_id=workspace.id,
            provider="example_crm",
            external_account_id="recovery-crm",
            status="connected",
        )
        session.add(integration)
        session.add(WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="recovery-owner",
            role="owner",
            status="active",
        ))
        await session.commit()
        workspace_id, connection_id = workspace.id, integration.id

    async def override_db():
        async with factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="recovery-owner", issuer="test-issuer")

    app = FastAPI()
    app.include_router(workspace_api.router)
    app.dependency_overrides[workspace_api.get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity
    body = {
        "event_id": "crm-event-recovery-1",
        "entity_type": "contact",
        "external_record_id": "contact-recovery-1",
        "event_type": "contact.updated",
        "source_version": "rev-1",
        "payload": {"name": "Recovery Contact"},
    }
    ingest_url = f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/events"
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            created = await client.post(ingest_url, json=body)
            assert created.status_code == 202, created.text
            event_id = created.json()["event_record_id"]

            async with factory() as session:
                row = await session.get(IntegrationEvent, UUID(event_id))
                row.status = "dead_letter"
                row.attempts = 5
                row.last_error = "test dead-letter condition"
                await session.commit()

            history = await client.get(f"/api/v1/workspaces/{workspace_id}/events")
            assert history.status_code == 200
            assert len(history.json()["items"]) == 1
            assert history.json()["items"][0]["provider"] == "example_crm"
            assert "payload" not in history.json()["items"][0]

            recovered = await client.post(
                f"/api/v1/workspaces/{workspace_id}/events/{event_id}/retry"
            )
            assert recovered.status_code == 202, recovered.text
            assert recovered.json()["status"] == "queued"

        async with factory() as session:
            row = await session.get(IntegrationEvent, UUID(event_id))
            deliveries = (await session.scalars(select(IntegrationEventOutbox))).all()
            assert row.status == "queued"
            assert row.recovered_at is not None
            assert len(deliveries) == 2
            assert all(item.workspace_id == workspace_id for item in deliveries)
            assert all(item.connection_id == connection_id for item in deliveries)
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()