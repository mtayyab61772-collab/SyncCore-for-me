import pytest
import httpx
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import workspaces as workspace_api
from app.config import Settings
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.core.errors import install_safe_validation_error_handler
from app.models import Base, IntegrationConnection, IntegrationCredentialAudit, Workspace, WorkspaceMember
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


def test_shopify_client_uses_only_selected_workspace_credentials():
    settings = Settings(_env_file=None)
    connection = _connection(
        "shopify", "alpha.myshopify.com",
        {"shop_domain": "alpha.myshopify.com"},
    )
    connector = build_workspace_connector(
        connection,
        {"client_id": "workspace-alpha-client", "client_secret": "workspace-alpha-secret"},
        settings,
    )
    assert connector.settings.shopify_shop_domain == "alpha.myshopify.com"
    assert connector.settings.shopify_client_id == "workspace-alpha-client"
    assert connector.settings.shopify_client_secret == "workspace-alpha-secret"
    # The process-wide settings object is not mutated by a workspace request.
    assert settings.shopify_client_id is None
    assert settings.shopify_client_secret is None


def test_sap_client_uses_workspace_api_key_and_approved_sandbox():
    settings = Settings(_env_file=None)
    connector = build_workspace_connector(
        _connection("sap_s4hana", "sap-sandbox-account"),
        {"api_key": "workspace-specific-sap-key"},
        settings,
    )
    assert connector.settings.sap_api_key == "workspace-specific-sap-key"
    assert connector.settings.sap_sandbox_base_url == "https://sandbox.api.sap.com/s4hanacloud"
    assert settings.sap_api_key is None


@pytest.mark.parametrize(
    "domain",
    ["https://alpha.myshopify.com", "alpha.myshopify.com/path", "localhost", "alpha.myshopify.com:443"],
)
def test_shopify_workspace_domain_rejects_urls_paths_and_non_store_hosts(domain):
    connection = _connection("shopify", domain, {"shop_domain": domain})
    with pytest.raises(WorkspaceConnectorError):
        build_workspace_connector(
            connection,
            {"client_id": "client", "client_secret": "secret"},
            Settings(_env_file=None),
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
            provider="shopify",
            external_account_id="alpha.myshopify.com",
            configuration_json={"shop_domain": "alpha.myshopify.com"},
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
            {"client_id": "private-client-id", "client_secret": "private-client-secret"},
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
            "account_id": "alpha.myshopify.com",
            "granted_scopes": ["read_products"],
            "message": "Shopify connection verified with a read-only shop query.",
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
            assert payload["granted_scopes"] == ["read_products"]
            assert payload["sync_enabled"] is False
            assert "private-client-secret" not in verified.text

            data_url = (
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/data/products"
            )
            data = await client.get(data_url, params={"limit": 10})
            assert data.status_code == 200, data.text
            assert data.json()["data"]["items"][0]["id"] == "product-1"
            assert built
            assert built[-1][1] == {
                "client_id": "private-client-id",
                "client_secret": "private-client-secret",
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
async def test_shopify_verification_confirms_the_returned_store_identity(monkeypatch):
    from app.connectors.shopify import ShopifyConnector
    from app.services.workspace_connectors import verify_workspace_connector

    connector = build_workspace_connector(
        _connection("shopify", "alpha.myshopify.com"),
        {"client_id": "workspace-client", "client_secret": "workspace-secret"},
        Settings(_env_file=None),
    )

    async def matching_shop(self):
        return {
            "shop": {"name": "Alpha Store", "domain": "alpha.myshopify.com"},
            "granted_scopes": ["read_products"],
        }

    monkeypatch.setattr(ShopifyConnector, "get_shop_and_scopes", matching_shop)
    verified = await verify_workspace_connector("shopify", connector)
    assert verified["connected"] is True
    assert verified["account_id"] == "alpha.myshopify.com"
    assert verified["granted_scopes"] == ["read_products"]

    async def different_shop(self):
        return {
            "shop": {"name": "Other Store", "domain": "other.myshopify.com"},
            "granted_scopes": [],
        }

    monkeypatch.setattr(ShopifyConnector, "get_shop_and_scopes", different_shop)
    with pytest.raises(WorkspaceConnectorError, match="did not match"):
        await verify_workspace_connector("shopify", connector)


@pytest.mark.asyncio
async def test_workspace_read_service_uses_existing_read_only_connector_methods(monkeypatch):
    from app.connectors.sap_s4hana import SAPS4HANAConnector
    from app.connectors.shopify import ShopifyConnector
    from app.services.workspace_connectors import fetch_workspace_data

    shopify = ShopifyConnector(Settings(_env_file=None))
    observed = {}

    async def fake_products(*, first, after):
        observed.update({"first": first, "after": after})
        return {"items": [{"id": "shopify-product"}], "count": 1}

    monkeypatch.setattr(shopify, "get_products", fake_products)
    shopify_result = await fetch_workspace_data(
        "shopify", shopify, "products", limit=17, cursor="cursor-17"
    )
    assert observed == {"first": 17, "after": "cursor-17"}
    assert shopify_result["mode"] == "read_only"
    assert shopify_result["data"]["items"][0]["id"] == "shopify-product"

    sap = SAPS4HANAConnector(Settings(_env_file=None, sap_api_key="workspace-sap-key"))

    async def fake_collection(resource, *, top):
        observed.update({"resource": resource, "top": top})
        return {"items": [{"Product": "SAP-001"}], "read_only": True}

    monkeypatch.setattr(sap, "get_collection", fake_collection)
    sap_result = await fetch_workspace_data(
        "sap_s4hana", sap, "products", limit=23
    )
    assert observed["resource"] == "products"
    assert observed["top"] == 23
    assert sap_result["data"]["items"][0]["Product"] == "SAP-001"
    assert sap_result["mode"] == "read_only"

[executed on device: DESKTOP-4C8LBMF (268e89c4-fa17-4b03-959e-10daa79d4576)]