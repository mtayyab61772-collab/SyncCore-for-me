import pytest
import httpx
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import workspaces as workspace_api
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.core.errors import install_safe_validation_error_handler
from app.models import Base, IntegrationConnection, Workspace, WorkspaceMember


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["zoho_inventory"])
async def test_partial_or_planned_provider_cannot_be_registered_as_workspace_connection(provider):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        workspace = Workspace(name="Connector Admission", slug="connector-admission")
        session.add(workspace)
        await session.flush()
        session.add(
            WorkspaceMember(
                workspace_id=workspace.id,
                identity_provider="test-issuer",
                external_user_id="workspace-owner",
                role="owner",
                status="active",
            )
        )
        await session.commit()
        workspace_id = workspace.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="workspace-owner", issuer="test-issuer")

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(workspace_api.router)
    app.dependency_overrides[workspace_api.get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post(
                f"/api/v1/workspaces/{workspace_id}/connections",
                json={
                    "provider": provider,
                    "external_account_id": "account-001",
                    "display_name": "Not yet connectable",
                    "configuration": {},
                },
            )
            assert response.status_code == 409, response.text
            assert "workspace-isolated adapter" in response.json()["detail"]

        async with session_factory() as session:
            rows = (await session.scalars(
                select(IntegrationConnection).where(
                    IntegrationConnection.workspace_id == workspace_id
                )
            )).all()
            assert rows == []
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_verified_workspace_provider_can_be_registered_pending_verification():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        workspace = Workspace(name="Verified Connector", slug="verified-connector")
        session.add(workspace)
        await session.flush()
        session.add(
            WorkspaceMember(
                workspace_id=workspace.id,
                identity_provider="test-issuer",
                external_user_id="workspace-owner",
                role="owner",
                status="active",
            )
        )
        await session.commit()
        workspace_id = workspace.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="workspace-owner", issuer="test-issuer")

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(workspace_api.router)
    app.dependency_overrides[workspace_api.get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post(
                f"/api/v1/workspaces/{workspace_id}/connections",
                json={
                    "provider": "woocommerce",
                    "external_account_id": "store.example.com",
                    "display_name": "Alpha Store",
                    "configuration": {"base_url": "https://store.example.com"},
                },
            )
            assert response.status_code == 201, response.text
            payload = response.json()
            assert payload["provider"] == "woocommerce"
            assert payload["status"] == "pending"
            assert payload["sync_enabled"] is False
            assert payload["credential_configured"] is False
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_woocommerce_can_be_registered_as_workspace_isolated_read_only_connection():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        workspace = Workspace(name="WooCommerce Workspace", slug="woo-workspace")
        session.add(workspace)
        await session.flush()
        session.add(WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="woo-owner",
            role="owner",
            status="active",
        ))
        await session.commit()
        workspace_id = workspace.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="woo-owner", issuer="test-issuer")

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(workspace_api.router)
    app.dependency_overrides[workspace_api.get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post(
                f"/api/v1/workspaces/{workspace_id}/connections",
                json={
                    "provider": "woocommerce",
                    "external_account_id": "shop.example.com",
                    "display_name": "Woo Store",
                    "auth_type": "consumer_key_secret",
                    "configuration": {"base_url": "https://shop.example.com"},
                },
            )
            assert response.status_code == 201, response.text
            payload = response.json()
            assert payload["provider"] == "woocommerce"
            assert payload["status"] == "pending"
            assert payload["sync_enabled"] is False
            assert payload["credential_configured"] is False
            assert payload["capabilities"]["implementation_status"] == "read_only"
            assert payload["capabilities"]["supported_entities"] == ["product", "order"]
            assert payload["capabilities"]["sdk_capabilities"] == ["read", "schema_discovery"]

            invalid = await client.post(
                f"/api/v1/workspaces/{workspace_id}/connections",
                json={
                    "provider": "woocommerce",
                    "external_account_id": "127.0.0.1",
                    "display_name": "Unsafe Store",
                    "auth_type": "consumer_key_secret",
                    "configuration": {"base_url": "https://127.0.0.1"},
                },
            )
            assert invalid.status_code == 422

        async with session_factory() as session:
            rows = (await session.scalars(
                select(IntegrationConnection).where(
                    IntegrationConnection.workspace_id == workspace_id
                )
            )).all()
            assert len(rows) == 1
            assert rows[0].provider == "woocommerce"
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_erpnext_can_be_registered_as_workspace_isolated_read_only_connection():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        workspace = Workspace(name="ERPNext Admission", slug="erpnext-admission")
        session.add(workspace)
        await session.flush()
        session.add(WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="erpnext-owner",
            role="owner",
            status="active",
        ))
        await session.commit()
        workspace_id = workspace.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="erpnext-owner", issuer="test-issuer")

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(workspace_api.router)
    app.dependency_overrides[workspace_api.get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            valid = await client.post(
                f"/api/v1/workspaces/{workspace_id}/connections",
                json={
                    "provider": "erpnext",
                    "external_account_id": "erp.example.com",
                    "display_name": "ERP Production",
                    "auth_type": "api_key_secret",
                    "configuration": {"base_url": "https://erp.example.com"},
                },
            )
            assert valid.status_code == 201, valid.text
            payload = valid.json()
            assert payload["provider"] == "erpnext"
            assert payload["status"] == "pending"
            assert payload["sync_enabled"] is False
            assert payload["credential_configured"] is False
            assert payload["capabilities"]["implementation_status"] == "read_only"
            assert payload["capabilities"]["supported_entities"] == [
                "product", "contact", "company", "customer", "supplier", "address",
                "location", "warehouse", "inventory_balance", "sales_order",
                "purchase_order", "shipment", "invoice", "payment", "employee",
            ]
            assert payload["capabilities"]["sdk_capabilities"] == ["read", "schema_discovery"]

            invalid = await client.post(
                f"/api/v1/workspaces/{workspace_id}/connections",
                json={
                    "provider": "erpnext",
                    "external_account_id": "127.0.0.1",
                    "display_name": "Unsafe ERP",
                    "auth_type": "api_key_secret",
                    "configuration": {"base_url": "https://127.0.0.1"},
                },
            )
            assert invalid.status_code == 422

        async with session_factory() as session:
            rows = (await session.scalars(
                select(IntegrationConnection).where(
                    IntegrationConnection.workspace_id == workspace_id
                )
            )).all()
            assert len(rows) == 1
            assert rows[0].provider == "erpnext"
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_hubspot_can_be_registered_as_workspace_isolated_read_only_connection():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        workspace = Workspace(name="HubSpot Admission", slug="hubspot-admission")
        session.add(workspace)
        await session.flush()
        session.add(WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="hubspot-owner",
            role="owner",
            status="active",
        ))
        await session.commit()
        workspace_id = workspace.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="hubspot-owner", issuer="test-issuer")

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(workspace_api.router)
    app.dependency_overrides[workspace_api.get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            valid = await client.post(
                f"/api/v1/workspaces/{workspace_id}/connections",
                json={
                    "provider": "hubspot",
                    "external_account_id": "12345678",
                    "display_name": "HubSpot Main Portal",
                    "auth_type": "private_app_token",
                    "configuration": {},
                },
            )
            assert valid.status_code == 201, valid.text
            payload = valid.json()
            assert payload["provider"] == "hubspot"
            assert payload["status"] == "pending"
            assert payload["sync_enabled"] is False
            assert payload["credential_configured"] is False
            assert payload["capabilities"]["implementation_status"] == "read_only"
            assert payload["capabilities"]["supported_entities"] == ["contact", "company"]
            assert payload["capabilities"]["sdk_capabilities"] == ["read", "schema_discovery"]

            invalid = await client.post(
                f"/api/v1/workspaces/{workspace_id}/connections",
                json={
                    "provider": "hubspot",
                    "external_account_id": "not-a-portal-id",
                    "display_name": "Invalid HubSpot",
                    "auth_type": "private_app_token",
                    "configuration": {},
                },
            )
            assert invalid.status_code == 422

        async with session_factory() as session:
            rows = (await session.scalars(
                select(IntegrationConnection).where(
                    IntegrationConnection.workspace_id == workspace_id
                )
            )).all()
            assert len(rows) == 1
            assert rows[0].provider == "hubspot"
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()



@pytest.mark.asyncio
async def test_salesforce_can_be_registered_as_workspace_isolated_read_only_connection():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        workspace = Workspace(name="Salesforce Admission", slug="salesforce-admission")
        session.add(workspace)
        await session.flush()
        session.add(WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="salesforce-owner",
            role="owner",
            status="active",
        ))
        await session.commit()
        workspace_id = workspace.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="salesforce-owner", issuer="test-issuer")

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(workspace_api.router)
    app.dependency_overrides[workspace_api.get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            url = f"/api/v1/workspaces/{workspace_id}/connections"
            response = await client.post(url, json={
                "provider": "salesforce",
                "external_account_id": "acme.my.salesforce.com",
                "display_name": "Acme Salesforce",
                "auth_type": "access_token",
                "configuration": {
                    "instance_url": "https://acme.my.salesforce.com",
                },
            })
            assert response.status_code == 201, response.text
            payload = response.json()
            assert payload["provider"] == "salesforce"
            assert payload["status"] == "pending"
            assert payload["sync_enabled"] is False
            assert payload["credential_configured"] is False
            assert payload["capabilities"]["implementation_status"] == "read_only"
            assert payload["capabilities"]["supported_entities"] == ["contact", "company"]
            assert payload["capabilities"]["supported_operations"] == ["read", "schema_discovery"]
            assert payload["capabilities"]["multi_account_ready"] is True

            invalid = await client.post(url, json={
                "provider": "salesforce",
                "external_account_id": "evil.example.com",
                "auth_type": "access_token",
                "configuration": {"instance_url": "https://evil.example.com"},
            })
            assert invalid.status_code == 422

        async with session_factory() as session:
            rows = (await session.scalars(select(IntegrationConnection).where(
                IntegrationConnection.workspace_id == workspace_id
            ))).all()
            assert len(rows) == 1
            assert rows[0].provider == "salesforce"
            assert rows[0].sync_enabled is False
            assert rows[0].status == "pending"
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_salesforce_can_be_registered_as_workspace_read_only_connection():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        workspace = Workspace(name="Salesforce Admission", slug="salesforce-admission")
        session.add(workspace)
        await session.flush()
        session.add(WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="salesforce-owner",
            role="owner",
            status="active",
        ))
        await session.commit()
        workspace_id = workspace.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="salesforce-owner", issuer="test-issuer")

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(workspace_api.router)
    app.dependency_overrides[workspace_api.get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            valid = await client.post(
                f"/api/v1/workspaces/{workspace_id}/connections",
                json={
                    "provider": "salesforce",
                    "external_account_id": "acme.my.salesforce.com",
                    "display_name": "Salesforce Production",
                    "auth_type": "access_token",
                    "configuration": {"instance_url": "https://acme.my.salesforce.com"},
                },
            )
            assert valid.status_code == 201, valid.text
            payload = valid.json()
            assert payload["provider"] == "salesforce"
            assert payload["status"] == "pending"
            assert payload["sync_enabled"] is False
            assert payload["credential_configured"] is False
            assert payload["capabilities"]["implementation_status"] == "read_only"
            assert payload["capabilities"]["supported_entities"] == ["contact", "company"]
            assert payload["capabilities"]["sdk_capabilities"] == ["read", "schema_discovery"]

            invalid = await client.post(
                f"/api/v1/workspaces/{workspace_id}/connections",
                json={
                    "provider": "salesforce",
                    "external_account_id": "attacker.example.com",
                    "display_name": "Invalid Salesforce",
                    "auth_type": "access_token",
                    "configuration": {"instance_url": "https://attacker.example.com"},
                },
            )
            assert invalid.status_code == 422

        async with session_factory() as session:
            rows = (await session.scalars(
                select(IntegrationConnection).where(
                    IntegrationConnection.workspace_id == workspace_id
                )
            )).all()
            assert len(rows) == 1
            assert rows[0].provider == "salesforce"
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()