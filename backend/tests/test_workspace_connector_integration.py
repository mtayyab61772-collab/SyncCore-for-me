import json
import pytest
import httpx
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import workspaces as workspace_api
from app.config import Settings
from app.connectors.salesforce_workspace import SALESFORCE_API_BASE
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.core.errors import install_safe_validation_error_handler
from app.models import (
    Base,
    IntegrationConnection,
    IntegrationCredentialAudit,
    SemanticSchemaSnapshot,
    Workspace,
    WorkspaceMember,
)
from app.services.secret_store import InMemorySecretStore
from app.services.workspace_connectors import (
    WorkspaceConnectorError,
    build_workspace_connector,
)


def _connection(provider, external_account_id, configuration=None):
    return IntegrationConnection(
        workspace_id=None,
        provider=provider,
        external_account_id=external_account_id,
        configuration_json=configuration or {},
    )


@pytest.mark.asyncio
async def test_workspace_verify_and_read_routes_use_scoped_credentials(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    secret_store = InMemorySecretStore()
    async with session_factory() as session:
        workspace = Workspace(name="Workspace Alpha", slug="workspace-alpha")
        session.add(workspace)
        await session.flush()
        connection = IntegrationConnection(
            workspace_id=workspace.id,
            provider="woocommerce",
            external_account_id="alpha.example.com",
            configuration_json={"base_url": "https://alpha.example.com"},
            status="credentials_stored_unverified",
            sync_enabled=False,
        )
        session.add(connection)
        session.add(WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="owner-alpha",
            role="owner",
            status="active",
        ))
        await session.flush()
        await secret_store.put(
            "synccore://workspace-alpha/connection-alpha",
            {"consumer_key": "private-consumer-key", "consumer_secret": "private-consumer-secret"},
        )
        connection.credential_ref = "synccore://workspace-alpha/connection-alpha"
        await session.commit()
        workspace_id = workspace.id
        connection_id = connection.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="owner-alpha", issuer="test-issuer")

    built = []
    async def fake_verify(provider, connector):
        return {
            "connected": True,
            "account_name": "Alpha Store",
            "account_id": "alpha.example.com",
            "granted_scopes": ["read"],
            "message": "Workspace connector verified with a read-only account query.",
        }

    async def fake_fetch(provider, connector, entity_type, *, limit=50, cursor=None):
        return {
            "provider": provider,
            "entity_type": entity_type,
            "mode": "read_only",
            "data": {"items": [{"id": "product-1"}], "limit": limit},
        }

    def fake_build(connection, credentials):
        built.append((connection.provider, dict(credentials)))
        return object()

    monkeypatch.setattr(workspace_api, "get_secret_store", lambda: secret_store)
    monkeypatch.setattr(workspace_api, "build_workspace_connector", fake_build)
    monkeypatch.setattr(workspace_api, "verify_workspace_connector", fake_verify)
    monkeypatch.setattr(workspace_api, "fetch_workspace_data", fake_fetch)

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
            verify_url = (
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/verify"
            )
            verified = await client.post(verify_url)
            assert verified.status_code == 200, verified.text
            payload = verified.json()
            assert payload["connected"] is True
            assert payload["status"] == "connected"
            assert payload["granted_scopes"] == ["read"]
            assert payload["sync_enabled"] is False
            assert "private-consumer-secret" not in verified.text

            data_url = (
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/data/products"
            )
            data = await client.get(data_url, params={"limit": 10})
            assert data.status_code == 200, data.text
            assert data.json()["data"]["items"][0]["id"] == "product-1"
            assert built
            assert built[-1][1] == {
                "consumer_key": "private-consumer-key",
                "consumer_secret": "private-consumer-secret",
            }

        async with session_factory() as session:
            saved = await session.get(IntegrationConnection, connection_id)
            assert saved.status == "connected"
            assert saved.last_verified_at is not None
            assert saved.sync_enabled is False
            audit = (await session.scalars(
                select(IntegrationCredentialAudit).where(
                    IntegrationCredentialAudit.connection_id == connection_id
                ).order_by(IntegrationCredentialAudit.created_at.asc())
            )).all()
            assert [item.action for item in audit] == ["verified"]
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_woocommerce_workspace_api_verification_read_and_schema_discovery(monkeypatch):
    from app.connectors.woocommerce_workspace import WooCommerceWorkspaceAdapter

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    secret_store = InMemorySecretStore()

    async with session_factory() as session:
        workspace = Workspace(name="Woo API Workspace", slug="woo-api-workspace")
        session.add(workspace)
        await session.flush()
        connection = IntegrationConnection(
            workspace_id=workspace.id,
            provider="woocommerce",
            external_account_id="shop.example.com",
            configuration_json={"base_url": "https://shop.example.com"},
            status="credentials_stored_unverified",
            sync_enabled=False,
        )
        session.add(connection)
        session.add(WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="woo-api-owner",
            role="owner",
            status="active",
        ))
        await session.flush()
        credential_ref = "synccore://workspace-woo-api/connection-1"
        await secret_store.put(
            credential_ref,
            {"consumer_key": "ck_workspace_only", "consumer_secret": "cs_workspace_only"},
        )
        connection.credential_ref = credential_ref
        await session.commit()
        workspace_id = workspace.id
        connection_id = connection.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="woo-api-owner", issuer="test-issuer")

    async def allow_public_dns(self):
        return None

    async def fake_get_page(self, entity_type, *, page, limit):
        assert entity_type in {"products", "orders"}
        assert limit <= 25
        return (
            [{
                "id": 712,
                "name": "Private product sample value",
                "price": "88.50",
                "nested": {"supplier_code": "SECRET-SAMPLE-VALUE"},
            }],
            1,
            False,
        )

    monkeypatch.setattr(workspace_api, "get_secret_store", lambda: secret_store)
    monkeypatch.setattr(WooCommerceWorkspaceAdapter, "_assert_public_dns", allow_public_dns)
    monkeypatch.setattr(WooCommerceWorkspaceAdapter, "_get_page", fake_get_page)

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
            verify_url = (
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/verify"
            )
            verified = await client.post(verify_url)
            assert verified.status_code == 200, verified.text
            verify_payload = verified.json()
            assert verify_payload["connected"] is True
            assert verify_payload["status"] == "connected"
            assert verify_payload["account_id"] == "shop.example.com"
            assert verify_payload["sync_enabled"] is False
            assert "cs_workspace_only" not in verified.text

            data_url = (
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/data/products"
            )
            read_result = await client.get(data_url, params={"limit": 25})
            assert read_result.status_code == 200, read_result.text
            assert read_result.json()["mode"] == "read_only"
            assert read_result.json()["data"]["items"][0]["id"] == 712

            schema_url = (
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/schemas/products/discover"
            )
            schema_result = await client.post(schema_url)
            assert schema_result.status_code == 201, schema_result.text
            schema_payload = schema_result.json()
            assert schema_payload["provider"] == "woocommerce"
            assert schema_payload["entity_type"] == "products"
            assert schema_payload["schema"]["sample_values_persisted"] is False
            assert schema_payload["source_metadata"]["sample_values_persisted"] is False
            assert schema_payload["field_count"] >= 4
            schema_text = str(schema_payload["schema"])
            assert "Private product sample value" not in schema_text
            assert "88.50" not in schema_text
            assert "SECRET-SAMPLE-VALUE" not in schema_text

        async with session_factory() as session:
            saved_connection = await session.get(IntegrationConnection, connection_id)
            assert saved_connection.status == "connected"
            assert saved_connection.sync_enabled is False
            snapshots = (
                await session.scalars(
                    select(SemanticSchemaSnapshot).where(
                        SemanticSchemaSnapshot.integration_connection_id == connection_id
                    )
                )
            ).all()
            assert len(snapshots) == 1
            stored_schema = snapshots[0].schema_json
            assert "Private product sample value" not in str(stored_schema)
            assert "88.50" not in str(stored_schema)
            assert "SECRET-SAMPLE-VALUE" not in str(stored_schema)
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_erpnext_workspace_api_verification_read_and_schema_discovery(monkeypatch):
    from app.connectors.erpnext_workspace import ERPNextWorkspaceAdapter

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    secret_store = InMemorySecretStore()

    async with session_factory() as session:
        workspace = Workspace(name="ERPNext API Workspace", slug="erpnext-api-workspace")
        session.add(workspace)
        await session.flush()
        connection = IntegrationConnection(
            workspace_id=workspace.id,
            provider="erpnext",
            external_account_id="erp.example.com",
            configuration_json={"base_url": "https://erp.example.com"},
            status="credentials_stored_unverified",
            sync_enabled=False,
        )
        session.add(connection)
        session.add(WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="erpnext-api-owner",
            role="owner",
            status="active",
        ))
        await session.flush()
        credential_ref = "synccore://workspace-erpnext-api/connection-1"
        await secret_store.put(
            credential_ref,
            {"api_key": "workspace-api-key", "api_secret": "workspace-api-secret"},
        )
        connection.credential_ref = credential_ref
        await session.commit()
        workspace_id = workspace.id
        connection_id = connection.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="erpnext-api-owner", issuer="test-issuer")

    async def fake_get_json(self, path, *, params=None):
        if path == "api/method/frappe.auth.get_logged_user":
            return {"message": "integration-user@example.com"}
        assert path == "api/resource/Item"
        assert params is not None
        assert json.loads(params["fields"])[0] == "name"
        return {
            "data": [{
                "name": "ITEM-PRIVATE-001",
                "item_name": "ERP Sample Confidential Product",
                "standard_rate": 77.50,
                "custom_internal_note": "PRIVATE-NOTE",
            }]
        }

    monkeypatch.setattr(workspace_api, "get_secret_store", lambda: secret_store)
    monkeypatch.setattr(ERPNextWorkspaceAdapter, "_get_json", fake_get_json)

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
            verify_url = (
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/verify"
            )
            verified = await client.post(verify_url)
            assert verified.status_code == 200, verified.text
            assert verified.json()["connected"] is True
            assert verified.json()["status"] == "connected"
            assert verified.json()["account_id"] == "erp.example.com"
            assert verified.json()["sync_enabled"] is False
            assert "workspace-api-secret" not in verified.text

            data_url = (
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/data/product"
            )
            read_result = await client.get(data_url, params={"limit": 25})
            assert read_result.status_code == 200, read_result.text
            assert read_result.json()["mode"] == "read_only"
            assert read_result.json()["data"]["items"][0]["name"] == "ITEM-PRIVATE-001"

            schema_url = (
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/schemas/product/discover"
            )
            schema_result = await client.post(schema_url)
            assert schema_result.status_code == 201, schema_result.text
            schema_payload = schema_result.json()
            assert schema_payload["provider"] == "erpnext"
            assert schema_payload["entity_type"] == "product"
            assert schema_payload["schema"]["sample_values_persisted"] is False
            assert schema_payload["source_metadata"]["sample_values_persisted"] is False
            schema_text = str(schema_payload["schema"])
            assert "ERP Sample Confidential Product" not in schema_text
            assert "77.50" not in schema_text
            assert "PRIVATE-NOTE" not in schema_text

        async with session_factory() as session:
            saved_connection = await session.get(IntegrationConnection, connection_id)
            assert saved_connection.status == "connected"
            assert saved_connection.sync_enabled is False
            snapshots = (
                await session.scalars(
                    select(SemanticSchemaSnapshot).where(
                        SemanticSchemaSnapshot.integration_connection_id == connection_id
                    )
                )
            ).all()
            assert len(snapshots) == 1
            assert "ERP Sample Confidential Product" not in str(snapshots[0].schema_json)
            assert "77.50" not in str(snapshots[0].schema_json)
            assert "PRIVATE-NOTE" not in str(snapshots[0].schema_json)
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_hubspot_workspace_api_verification_read_and_schema_discovery(monkeypatch):
    from app.connectors.hubspot_workspace import HubSpotWorkspaceAdapter

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    secret_store = InMemorySecretStore()

    async with session_factory() as session:
        workspace = Workspace(name="HubSpot API Workspace", slug="hubspot-api-workspace")
        session.add(workspace)
        await session.flush()
        connection = IntegrationConnection(
            workspace_id=workspace.id,
            provider="hubspot",
            external_account_id="12345678",
            configuration_json={},
            status="credentials_stored_unverified",
            sync_enabled=False,
        )
        session.add(connection)
        session.add(WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="hubspot-api-owner",
            role="owner",
            status="active",
        ))
        await session.flush()
        credential_ref = "synccore://workspace-hubspot-api/connection-1"
        await secret_store.put(
            credential_ref,
            {"private_app_token": "pat-workspace-only-secret"},
        )
        connection.credential_ref = credential_ref
        await session.commit()
        workspace_id = workspace.id
        connection_id = connection.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="hubspot-api-owner", issuer="test-issuer")

    async def fake_get_page(self, entity_type, *, after=None, limit=100):
        assert entity_type in {"contact", "company"}
        assert limit <= 100
        return (
            [{
                "id": "9988",
                "properties": {
                    "email": "private-sample@example.com",
                    "firstname": "Private Person",
                    "custom_private": "NEVER-STORE",
                },
            }],
            None,
        )

    monkeypatch.setattr(workspace_api, "get_secret_store", lambda: secret_store)
    monkeypatch.setattr(HubSpotWorkspaceAdapter, "_get_page", fake_get_page)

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
            verify_url = (
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/verify"
            )
            verified = await client.post(verify_url)
            assert verified.status_code == 200, verified.text
            assert verified.json()["connected"] is True
            assert verified.json()["status"] == "connected"
            assert verified.json()["account_id"] == "12345678"
            assert verified.json()["sync_enabled"] is False
            assert "pat-workspace-only-secret" not in verified.text

            data_url = (
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/data/contact"
            )
            read_result = await client.get(data_url, params={"limit": 25})
            assert read_result.status_code == 200, read_result.text
            assert read_result.json()["mode"] == "read_only"
            assert read_result.json()["data"]["items"][0]["id"] == "9988"

            schema_url = (
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/schemas/contact/discover"
            )
            schema_result = await client.post(schema_url)
            assert schema_result.status_code == 201, schema_result.text
            payload = schema_result.json()
            assert payload["provider"] == "hubspot"
            assert payload["entity_type"] == "contact"
            assert payload["schema"]["sample_values_persisted"] is False
            assert payload["source_metadata"]["sample_values_persisted"] is False
            saved_text = str(payload["schema"])
            assert "private-sample@example.com" not in saved_text
            assert "Private Person" not in saved_text
            assert "NEVER-STORE" not in saved_text

        async with session_factory() as session:
            saved_connection = await session.get(IntegrationConnection, connection_id)
            assert saved_connection.status == "connected"
            assert saved_connection.sync_enabled is False
            snapshots = (
                await session.scalars(
                    select(SemanticSchemaSnapshot).where(
                        SemanticSchemaSnapshot.integration_connection_id == connection_id
                    )
                )
            ).all()
            assert len(snapshots) == 1
            snapshot_text = str(snapshots[0].schema_json)
            assert "private-sample@example.com" not in snapshot_text
            assert "Private Person" not in snapshot_text
            assert "NEVER-STORE" not in snapshot_text
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_hubspot_workspace_api_verification_read_and_schema_discovery(monkeypatch):
    from app.connectors.hubspot_workspace import HubSpotWorkspaceAdapter

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    secret_store = InMemorySecretStore()

    async with session_factory() as session:
        workspace = Workspace(name="HubSpot Lifecycle", slug="hubspot-lifecycle")
        session.add(workspace)
        await session.flush()
        connection = IntegrationConnection(
            workspace_id=workspace.id,
            provider="hubspot",
            external_account_id="12345678",
            configuration_json={},
            status="credentials_stored_unverified",
            sync_enabled=False,
        )
        session.add(connection)
        session.add(WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="hubspot-lifecycle-owner",
            role="owner",
            status="active",
        ))
        await session.flush()
        credential_ref = "synccore://hubspot-lifecycle/connection-1"
        await secret_store.put(
            credential_ref,
            {"private_app_token": "pat-hubspot-private-secret"},
        )
        connection.credential_ref = credential_ref
        await session.commit()
        workspace_id = workspace.id
        connection_id = connection.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(
            subject="hubspot-lifecycle-owner", issuer="test-issuer"
        )

    async def fake_get_page(self, entity_type, *, after=None, limit=100):
        assert entity_type in {"contact", "company"}
        assert limit <= 100
        return (
            [{
                "id": "4455",
                "properties": {
                    "email": "private@example.com",
                    "firstname": "Private Contact",
                    "secret_marker": "DO-NOT-PERSIST",
                },
            }],
            None,
        )

    monkeypatch.setattr(workspace_api, "get_secret_store", lambda: secret_store)
    monkeypatch.setattr(HubSpotWorkspaceAdapter, "_get_page", fake_get_page)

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
            verify_url = (
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/verify"
            )
            verified = await client.post(verify_url)
            assert verified.status_code == 200, verified.text
            assert verified.json()["connected"] is True
            assert verified.json()["status"] == "connected"
            assert verified.json()["account_id"] == "12345678"
            assert verified.json()["sync_enabled"] is False
            assert "pat-hubspot-private-secret" not in verified.text

            data_url = (
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/data/contact"
            )
            read_result = await client.get(data_url, params={"limit": 25})
            assert read_result.status_code == 200, read_result.text
            assert read_result.json()["mode"] == "read_only"
            assert read_result.json()["data"]["items"][0]["id"] == "4455"

            schema_url = (
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/schemas/contact/discover"
            )
            schema_result = await client.post(schema_url)
            assert schema_result.status_code == 201, schema_result.text
            payload = schema_result.json()
            assert payload["provider"] == "hubspot"
            assert payload["entity_type"] == "contact"
            assert payload["schema"]["sample_values_persisted"] is False
            assert payload["source_metadata"]["sample_values_persisted"] is False
            assert "private@example.com" not in str(payload["schema"])
            assert "Private Contact" not in str(payload["schema"])
            assert "DO-NOT-PERSIST" not in str(payload["schema"])

        async with session_factory() as session:
            saved_connection = await session.get(IntegrationConnection, connection_id)
            assert saved_connection.status == "connected"
            assert saved_connection.sync_enabled is False
            snapshots = (
                await session.scalars(
                    select(SemanticSchemaSnapshot).where(
                        SemanticSchemaSnapshot.integration_connection_id == connection_id
                    )
                )
            ).all()
            assert len(snapshots) == 1
            persisted = str(snapshots[0].schema_json)
            assert "private@example.com" not in persisted
            assert "Private Contact" not in persisted
            assert "DO-NOT-PERSIST" not in persisted
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_salesforce_workspace_api_verify_read_and_describe_schema(monkeypatch):
    from app.connectors.salesforce_workspace import (
        SALESFORCE_API_BASE,
        SalesforceWorkspaceAdapter,
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    secret_store = InMemorySecretStore()

    async with session_factory() as session:
        workspace = Workspace(name="Salesforce API Workspace", slug="salesforce-api-workspace")
        session.add(workspace)
        await session.flush()
        connection = IntegrationConnection(
            workspace_id=workspace.id,
            provider="salesforce",
            external_account_id="acme.my.salesforce.com",
            configuration_json={"instance_url": "https://acme.my.salesforce.com"},
            status="credentials_stored_unverified",
            sync_enabled=False,
        )
        session.add(connection)
        session.add(WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="salesforce-api-owner",
            role="owner",
            status="active",
        ))
        await session.flush()
        credential_ref = "synccore://salesforce-api-workspace/connection-1"
        await secret_store.put(
            credential_ref,
            {"access_token": "workspace-salesforce-access-token"},
        )
        connection.credential_ref = credential_ref
        await session.commit()
        workspace_id = workspace.id
        connection_id = connection.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="salesforce-api-owner", issuer="test-issuer")

    async def fake_get_json(self, path, *, params=None):
        if path.endswith("/"):
            return {
                "sobjects": f"{SALESFORCE_API_BASE}/sobjects",
                "query": f"{SALESFORCE_API_BASE}/query",
            }
        if path.endswith("/query"):
            assert params is not None
            assert "FROM Contact" in params["q"]
            return {
                "totalSize": 1,
                "done": True,
                "records": [{
                    "Id": "003Private",
                    "FirstName": "Hidden Contact",
                    "Email": "hidden@example.com",
                }],
            }
        if path.endswith("/sobjects/Contact/describe"):
            return {
                "fields": [
                    {"name": "Id", "type": "id", "label": "Contact ID", "nillable": False},
                    {"name": "FirstName", "type": "string", "label": "First Name", "nillable": True},
                    {"name": "Email", "type": "email", "label": "Email", "nillable": True},
                    {"name": "Secret_Field__c", "type": "string", "label": "Internal Secret", "nillable": True},
                ]
            }
        raise AssertionError(f"Unexpected Salesforce route: {path}")

    monkeypatch.setattr(workspace_api, "get_secret_store", lambda: secret_store)
    monkeypatch.setattr(SalesforceWorkspaceAdapter, "_get_json", fake_get_json)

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
            verify_url = f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/verify"
            verified = await client.post(verify_url)
            assert verified.status_code == 200, verified.text
            assert verified.json()["connected"] is True
            assert verified.json()["status"] == "connected"
            assert verified.json()["account_id"] == "acme.my.salesforce.com"
            assert verified.json()["sync_enabled"] is False
            assert "workspace-salesforce-access-token" not in verified.text

            data_url = f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/data/contact"
            data_result = await client.get(data_url, params={"limit": 25})
            assert data_result.status_code == 200, data_result.text
            assert data_result.json()["mode"] == "read_only"
            assert data_result.json()["data"]["items"][0]["Id"] == "003Private"

            schema_url = f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/schemas/contact/discover"
            schema_result = await client.post(schema_url)
            assert schema_result.status_code == 201, schema_result.text
            schema_payload = schema_result.json()
            assert schema_payload["provider"] == "salesforce"
            assert schema_payload["sample_count"] == 0
            assert schema_payload["schema"]["sample_values_persisted"] is False
            schema_text = str(schema_payload["schema"])
            assert "Hidden Contact" not in schema_text
            assert "hidden@example.com" not in schema_text
            assert "Internal Secret" not in schema_text

        async with session_factory() as session:
            saved_connection = await session.get(IntegrationConnection, connection_id)
            assert saved_connection.status == "connected"
            assert saved_connection.sync_enabled is False
            snapshots = (
                await session.scalars(
                    select(SemanticSchemaSnapshot).where(
                        SemanticSchemaSnapshot.integration_connection_id == connection_id
                    )
                )
            ).all()
            assert len(snapshots) == 1
            persisted = str(snapshots[0].schema_json)
            assert "Hidden Contact" not in persisted
            assert "hidden@example.com" not in persisted
            assert "Internal Secret" not in persisted
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()