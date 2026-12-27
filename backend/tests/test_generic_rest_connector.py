import asyncio
import socket
from uuid import uuid4

import pytest

from app.connectors import generic_rest
from app.connectors.generic_rest import (
    GenericRestError,
    GenericRestWorkspaceAdapter,
    validate_generic_rest_configuration,
)
from app.config import Settings
from app.core.connector_contracts import ConnectionContext, ReadConnector
from app.models import IntegrationConnection
from app.services.workspace_connectors import (
    WorkspaceConnectorError,
    build_workspace_connector,
    fetch_workspace_data,
    get_workspace_connector_registry,
)


def _configuration(**overrides):
    value = {
        "base_url": "https://api.example.com",
        "entities": {
            "contacts": "/v1/contacts",
            "companies": "/v1/companies",
        },
        "response_key": "data",
        "auth_type": "bearer",
    }
    value.update(overrides)
    return value


def _context(configuration=None, provider="generic_rest"):
    return ConnectionContext(
        connection_id=uuid4(),
        workspace_id=uuid4(),
        provider=provider,
        external_account_id="api.example.com",
        configuration=configuration or _configuration(),
        credential_ref="secret://opaque",
    )


def test_generic_rest_configuration_requires_operator_allowlist():
    with pytest.raises(GenericRestError, match="disabled"):
        validate_generic_rest_configuration(_configuration(), "")

    base, endpoints, key = validate_generic_rest_configuration(
        _configuration(), "api.example.com"
    )
    assert base == "https://api.example.com"
    assert endpoints["contacts"] == "/v1/contacts"
    assert key == "data"


@pytest.mark.parametrize(
    "base_url",
    [
        "http://api.example.com",
        "https://evil.example.com",
        "https://127.0.0.1",
        "https://localhost",
        "https://user:password@api.example.com",
        "https://api.example.com:8443",
        "https://api.example.com?next=private",
        "https://api.example.com/v1",
        "https://api.example.com:invalid",
    ],
)
def test_generic_rest_rejects_unsafe_or_unapproved_base_urls(base_url):
    with pytest.raises(GenericRestError):
        validate_generic_rest_configuration(
            _configuration(base_url=base_url), "api.example.com"
        )


@pytest.mark.parametrize(
    "route",
    [
        "https://evil.example.com/data",
        "//evil.example.com/data",
        "/v1/../admin",
        "/v1/%2e%2e/admin",
        "/v1//admin",
        "/v1/data?url=http://127.0.0.1",
        "/v1/data#fragment",
        "/v1\\admin",
    ],
)
def test_generic_rest_rejects_unsafe_entity_routes(route):
    with pytest.raises(GenericRestError):
        validate_generic_rest_configuration(
            _configuration(entities={"contacts": route}),
            "api.example.com",
        )


def test_generic_rest_rejects_invalid_entity_keys_and_response_keys():
    with pytest.raises(GenericRestError):
        validate_generic_rest_configuration(
            _configuration(entities={"Contacts": "/v1/contacts"}),
            "api.example.com",
        )
    with pytest.raises(GenericRestError):
        validate_generic_rest_configuration(
            _configuration(response_key="data.items"),
            "api.example.com",
        )


def test_generic_rest_workspace_adapter_uses_registered_sdk_plugin():
    settings = Settings(
        _env_file=None,
        generic_rest_allowed_hosts_csv="api.example.com",
    )
    registry = get_workspace_connector_registry(settings)
    manifest = registry.get_manifest("generic_rest")
    assert manifest.capabilities == ("read", "schema_discovery")

    connection = IntegrationConnection(
        workspace_id=uuid4(),
        provider="generic_rest",
        external_account_id="api.example.com",
        display_name="Customer REST API",
        configuration_json=_configuration(),
        status="pending",
        sync_enabled=False,
    )
    connector = build_workspace_connector(
        connection,
        {"token": "workspace-secret"},
        settings,
    )
    assert isinstance(connector, GenericRestWorkspaceAdapter)
    assert isinstance(connector, ReadConnector)
    assert connector.provider == "generic_rest"


def test_generic_rest_workspace_adapter_rejects_without_host_allowlist():
    settings = Settings(_env_file=None, generic_rest_allowed_hosts_csv="")
    connection = IntegrationConnection(
        workspace_id=uuid4(),
        provider="generic_rest",
        external_account_id="api.example.com",
        configuration_json=_configuration(),
    )
    with pytest.raises(WorkspaceConnectorError, match="No installed connector plugin"):
        build_workspace_connector(connection, {"token": "token"}, settings)


class FakeResponse:
    def __init__(self, payload, status_code=200, *, content_length=None):
        import json
        self._body = json.dumps(payload).encode("utf-8")
        self.status_code = status_code
        self.is_error = status_code >= 400
        self.headers = {
            "content-length": str(content_length if content_length is not None else len(self._body))
        }

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def aiter_bytes(self):
        yield self._body


class FakeAsyncClient:
    response = FakeResponse({"data": [{"id": "contact-1"}], "has_more": True})
    calls = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs, self.kwargs))
        assert method == "GET"
        return self.response


@pytest.mark.asyncio
async def test_generic_rest_bounded_read_and_offset_pagination(monkeypatch):
    FakeAsyncClient.calls = []
    FakeAsyncClient.response = FakeResponse(
        {"data": [{"id": "c1"}, {"id": "c2"}], "has_more": True}
    )
    monkeypatch.setattr(generic_rest.httpx, "AsyncClient", FakeAsyncClient)
    connector = GenericRestWorkspaceAdapter(
        _context(),
        {"token": "not-for-logs"},
        allowed_hosts_csv="api.example.com",
    )
    monkeypatch.setattr(connector, "_assert_public_dns", _no_dns_check)

    result = await fetch_workspace_data(
        "generic_rest", connector, "contacts", limit=2
    )
    url, kwargs, client_options = FakeAsyncClient.calls[-1]
    assert url == "https://api.example.com/v1/contacts"
    assert kwargs["params"] == {"limit": 2, "offset": 0}
    assert kwargs["headers"]["Authorization"] == "Bearer not-for-logs"
    assert client_options["follow_redirects"] is False
    assert client_options["trust_env"] is False
    assert result["data"]["items"] == [{"id": "c1"}, {"id": "c2"}]
    assert result["data"]["has_more"] is True
    assert result["data"]["next_cursor"] == "2"

    await connector.fetch("contacts", connector.context, limit=2, cursor="2")
    assert FakeAsyncClient.calls[-1][1]["params"]["offset"] == 2


async def _no_dns_check():
    return None


@pytest.mark.asyncio
async def test_generic_rest_refuses_redirects(monkeypatch):
    FakeAsyncClient.calls = []
    FakeAsyncClient.response = FakeResponse({}, status_code=302)
    monkeypatch.setattr(generic_rest.httpx, "AsyncClient", FakeAsyncClient)
    connector = GenericRestWorkspaceAdapter(
        _context(),
        {"token": "token"},
        allowed_hosts_csv="api.example.com",
    )
    monkeypatch.setattr(connector, "_assert_public_dns", _no_dns_check)

    with pytest.raises(GenericRestError, match="redirects are blocked"):
        await connector.fetch("contacts", connector.context, limit=1)


@pytest.mark.asyncio
async def test_generic_rest_refuses_non_public_dns_resolution(monkeypatch):
    connector = GenericRestWorkspaceAdapter(
        _context(),
        {"token": "token"},
        allowed_hosts_csv="api.example.com",
    )

    class FakeLoop:
        async def getaddrinfo(self, *args, **kwargs):
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
            ]

    monkeypatch.setattr(asyncio, "get_running_loop", lambda: FakeLoop())
    with pytest.raises(GenericRestError, match="non-public network"):
        await connector._assert_public_dns()


@pytest.mark.asyncio
async def test_generic_rest_schema_discovery_returns_field_metadata_not_values(monkeypatch):
    connector = GenericRestWorkspaceAdapter(
        _context(),
        {"token": "token"},
        allowed_hosts_csv="api.example.com",
    )

    async def fake_fetch(entity_type, context, *, cursor=None, limit=100):
        from app.core.connector_contracts import ConnectorPage
        return ConnectorPage(records=(
            {"id": "c1", "email": "person@example.com", "phone": None},
            {"id": "c2", "email": "person2@example.com", "active": True},
        ))

    monkeypatch.setattr(connector, "fetch", fake_fetch)
    schema = await connector.discover_schema("contacts", connector.context)
    fields = {item["path"]: item for item in schema["fields"]}
    assert fields["id"]["types"] == ["string"]
    assert fields["phone"]["nullable"] is True
    assert schema["sample_count"] == 2
    assert schema["sample_values_persisted"] is False
    assert "person@example.com" not in str(schema)


@pytest.mark.asyncio
async def test_generic_rest_rejects_foreign_connection_context():
    connector = GenericRestWorkspaceAdapter(
        _context(),
        {"token": "token"},
        allowed_hosts_csv="api.example.com",
    )
    foreign = ConnectionContext(
        connection_id=connector.context.connection_id,
        workspace_id=uuid4(),
        provider="generic_rest",
        external_account_id="api.example.com",
        configuration=_configuration(),
    )
    with pytest.raises(GenericRestError, match="does not match"):
        await connector.fetch("contacts", foreign, limit=1)


def test_generic_rest_authentication_profiles_are_explicit():
    api_key_connector = GenericRestWorkspaceAdapter(
        _context(_configuration(auth_type="api_key_header", auth_header="X-Workspace-Key")),
        {"api_key": "sample-key"},
        allowed_hosts_csv="api.example.com",
    )
    assert api_key_connector._headers["X-Workspace-Key"] == "sample-key"

    basic_connector = GenericRestWorkspaceAdapter(
        _context(_configuration(auth_type="basic")),
        {"username": "user", "password": "pass"},
        allowed_hosts_csv="api.example.com",
    )
    assert basic_connector.auth_type == "basic"

    with pytest.raises(GenericRestError, match="not permitted"):
        GenericRestWorkspaceAdapter(
            _context(_configuration(auth_type="api_key_header", auth_header="Authorization")),
            {"api_key": "key"},
            allowed_hosts_csv="api.example.com",
        )


@pytest.mark.asyncio
async def test_generic_rest_connection_registration_requires_operator_allowlist(monkeypatch):
    import httpx
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.api import workspaces as workspace_api
    from app.core.auth import AuthenticatedIdentity, get_current_identity
    from app.core.errors import install_safe_validation_error_handler
    from app.config import Settings
    from app.core.connector_registry import get_connector_registry
    from app.models import Base, Workspace, WorkspaceMember
    from app.services.workspace_connectors import get_workspace_connector_registry

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        workspace = Workspace(name="Generic REST Workspace", slug="generic-rest-workspace")
        session.add(workspace)
        await session.flush()
        session.add(WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="rest-owner",
            role="owner",
            status="active",
        ))
        await session.commit()
        workspace_id = workspace.id
        oauth_workspace = Workspace(name="Generic REST OAuth Workspace", slug="generic-rest-oauth-workspace")
        session.add(oauth_workspace)
        await session.flush()
        session.add(WorkspaceMember(
            workspace_id=oauth_workspace.id,
            identity_provider="test-issuer",
            external_user_id="rest-owner",
            role="owner",
            status="active",
        ))
        await session.commit()
        oauth_workspace_id = oauth_workspace.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="rest-owner", issuer="test-issuer")

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(workspace_api.router)
    app.dependency_overrides[workspace_api.get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    request_body = {
        "provider": "generic_rest",
        "external_account_id": "api.example.com",
        "display_name": "Customer API",
        "auth_type": "bearer",
        "configuration": _configuration(),
    }
    try:
        # No operator allowlist means the feature is not admitted.
        disabled_settings = Settings(_env_file=None)
        monkeypatch.setattr(workspace_api, "get_settings", lambda: disabled_settings)
        monkeypatch.setattr(
            workspace_api,
            "get_workspace_connector_registry",
            lambda: get_workspace_connector_registry(disabled_settings),
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            disabled = await client.post(
                f"/api/v1/workspaces/{workspace_id}/connections",
                json=request_body,
            )
            assert disabled.status_code == 422, disabled.text
            assert "operator configures" in disabled.text.lower()

            allowed_settings = Settings(
                _env_file=None,
                generic_rest_allowed_hosts_csv="api.example.com",
            )
            monkeypatch.setattr(workspace_api, "get_settings", lambda: allowed_settings)
            monkeypatch.setattr(
                workspace_api,
                "get_workspace_connector_registry",
                lambda: get_workspace_connector_registry(allowed_settings),
            )
            created = await client.post(
                f"/api/v1/workspaces/{workspace_id}/connections",
                json=request_body,
            )
            assert created.status_code == 201, created.text
            result = created.json()
            assert result["provider"] == "generic_rest"
            assert result["configured_entities"] == ["companies", "contacts"]
            assert result["auth_type"] == "bearer"
            assert result["sync_enabled"] is False
            assert result["credential_configured"] is False

            oauth_body = {
                **request_body,
                "display_name": "OAuth2 Customer API",
                "auth_type": "oauth2_client_credentials",
                "configuration": _configuration(
                    auth_type="oauth2_client_credentials",
                    oauth_token_path="/identity/token",
                    oauth_scopes="contacts.read",
                ),
            }
            oauth_created = await client.post(
                f"/api/v1/workspaces/{oauth_workspace_id}/connections",
                json=oauth_body,
            )
            assert oauth_created.status_code == 201, oauth_created.text
            assert oauth_created.json()["auth_type"] == "oauth2_client_credentials"

            listed = await client.get(
                f"/api/v1/workspaces/{workspace_id}/connections",
            )
            assert listed.status_code == 200
            assert listed.json()["items"][0]["configured_entities"] == ["companies", "contacts"]
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_workspace_generic_rest_schema_discovery_persists_only_sanitized_metadata(monkeypatch):
    import httpx
    from fastapi import FastAPI
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.api import workspaces as workspace_api
    from app.core.auth import AuthenticatedIdentity, get_current_identity
    from app.core.errors import install_safe_validation_error_handler
    from app.core.connector_contracts import ConnectionContext, ConnectorPage
    from app.models import Base, IntegrationConnection, SemanticSchemaSnapshot, Workspace, WorkspaceMember
    from app.services.schema_discovery import discover_schema

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        workspace = Workspace(name="Schema Workspace", slug="schema-workspace")
        session.add(workspace)
        await session.flush()
        integration = IntegrationConnection(
            workspace_id=workspace.id,
            provider="generic_rest",
            external_account_id="api.example.com",
            display_name="Customer API",
            auth_type="bearer",
            configuration_json=_configuration(),
            status="connected",
            sync_enabled=False,
            credential_ref="secret://workspace/rest/one",
        )
        session.add(integration)
        session.add(WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="schema-owner",
            role="owner",
            status="active",
        ))
        await session.commit()
        workspace_id = workspace.id
        connection_id = integration.id

    class FakeSchemaConnector:
        provider = "generic_rest"

        def __init__(self):
            self.context = ConnectionContext(
                connection_id=connection_id,
                workspace_id=workspace_id,
                provider="generic_rest",
                external_account_id="api.example.com",
                configuration=_configuration(),
                credential_ref="secret://workspace/rest/one",
            )

        async def verify_connection(self, context):
            raise AssertionError("Schema discovery must not re-verify the provider.")

        async def fetch(self, entity_type, context, *, cursor=None, limit=100):
            return ConnectorPage(records=())

        async def discover_schema(self, entity_type, context):
            return discover_schema(
                [
                    {"id": "private-record-value", "email": "private@example.com", "active": True},
                    {"id": "second-private-value", "email": None, "active": False},
                ],
                entity_type=entity_type,
            )

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="schema-owner", issuer="test-issuer")

    async def fake_resolve(**kwargs):
        return {"token": "secret-token-not-returned"}

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(workspace_api.router)
    app.dependency_overrides[workspace_api.get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity
    monkeypatch.setattr(workspace_api, "resolve_connection_credentials", fake_resolve)
    monkeypatch.setattr(workspace_api, "_configured_secret_store", lambda: object())
    monkeypatch.setattr(
        workspace_api,
        "build_workspace_connector",
        lambda connection, credentials: FakeSchemaConnector(),
    )

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post(
                f"/api/v1/workspaces/{workspace_id}/connections/{connection_id}/schemas/contacts/discover"
            )
            assert response.status_code == 201, response.text
            body = response.json()
            assert body["provider"] == "generic_rest"
            assert body["entity_type"] == "contacts"
            assert body["field_count"] == 3
            assert body["schema"]["sample_values_persisted"] is False
            assert "private@example.com" not in response.text
            assert "private-record-value" not in response.text

        async with session_factory() as session:
            snapshot = await session.scalar(
                select(SemanticSchemaSnapshot).where(
                    SemanticSchemaSnapshot.integration_connection_id == connection_id
                )
            )
            assert snapshot is not None
            assert snapshot.provider == "generic_rest"
            assert snapshot.entity_type == "contacts"
            assert "private@example.com" not in str(snapshot.schema_json)
            assert "private-record-value" not in str(snapshot.schema_json)
            assert snapshot.source_metadata_json["sample_values_persisted"] is False
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        FakeResponse({"data": []}, content_length=(5 * 1024 * 1024) + 1),
        FakeResponse({"data": [{"value": "x" * (5 * 1024 * 1024 + 10)}]}, content_length=10),
    ],
)
async def test_generic_rest_rejects_oversized_response_bodies(monkeypatch, response):
    FakeAsyncClient.response = response
    FakeAsyncClient.calls = []
    monkeypatch.setattr(generic_rest.httpx, "AsyncClient", FakeAsyncClient)
    connector = GenericRestWorkspaceAdapter(
        _context(),
        {"token": "token"},
        allowed_hosts_csv="api.example.com",
    )
    monkeypatch.setattr(connector, "_assert_public_dns", _no_dns_check)

    with pytest.raises(GenericRestError, match="5 MiB safety limit"):
        await connector.fetch("contacts", connector.context, limit=1)



def test_generic_rest_oauth2_token_endpoint_is_confined_to_approved_host():
    base, endpoints, _ = validate_generic_rest_configuration(
        _configuration(
            auth_type="oauth2_client_credentials",
            oauth_token_path="/identity/token",
            oauth_scopes="contacts.read",
        ),
        "api.example.com",
    )
    assert base == "https://api.example.com"
    for unsafe in (
        "https://evil.example/token",
        "//evil.example/token",
        "/oauth/../admin",
        "/oauth/token?next=evil",
        "/oauth/%2e%2e/token",
    ):
        with pytest.raises(GenericRestError):
            validate_generic_rest_configuration(
                _configuration(
                    auth_type="oauth2_client_credentials",
                    oauth_token_path=unsafe,
                ),
                "api.example.com",
            )


def test_generic_rest_oauth2_requires_client_credentials():
    with pytest.raises(GenericRestError, match="client_id or client_secret"):
        GenericRestWorkspaceAdapter(
            _context(_configuration(auth_type="oauth2_client_credentials")),
            {"client_id": "client-only"},
            allowed_hosts_csv="api.example.com",
        )


@pytest.mark.asyncio
async def test_generic_rest_oauth2_token_is_cached_and_workspace_local(monkeypatch):
    import json

    class TokenResponse:
        status_code = 200
        is_error = False
        headers = {"content-length": "48"}

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def aiter_bytes(self):
            yield json.dumps({"access_token": "short-lived-access", "expires_in": 3600}).encode()

    class TokenClient:
        calls = []

        def __init__(self, **kwargs):
            self.options = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        def stream(self, method, url, **kwargs):
            self.calls.append((method, url, kwargs, self.options))
            return TokenResponse()

    TokenClient.calls = []
    monkeypatch.setattr(generic_rest.httpx, "AsyncClient", TokenClient)
    config = _configuration(
        auth_type="oauth2_client_credentials",
        oauth_token_path="/identity/token",
        oauth_scopes="contacts.read",
    )
    connector = GenericRestWorkspaceAdapter(
        _context(config),
        {"client_id": "workspace-client", "client_secret": "workspace-secret"},
        allowed_hosts_csv="api.example.com",
    )

    first, second = await asyncio.gather(
        connector._oauth2_access_token(),
        connector._oauth2_access_token(),
    )
    assert first == second == "short-lived-access"
    assert len(TokenClient.calls) == 1
    method, url, kwargs, options = TokenClient.calls[0]
    assert method == "POST"
    assert url == "https://api.example.com/identity/token"
    assert kwargs["data"]["grant_type"] == "client_credentials"
    assert kwargs["data"]["client_id"] == "workspace-client"
    assert kwargs["data"]["client_secret"] == "workspace-secret"
    assert kwargs["data"]["scope"] == "contacts.read"
    assert options["follow_redirects"] is False
    assert options["trust_env"] is False
    assert "workspace-secret" not in str(connector._headers)



@pytest.mark.asyncio
async def test_generic_rest_oauth2_access_token_is_attached_to_read_request(monkeypatch):
    FakeAsyncClient.calls = []
    FakeAsyncClient.response = FakeResponse({"data": [{"id": "oauth-contact"}]})
    monkeypatch.setattr(generic_rest.httpx, "AsyncClient", FakeAsyncClient)
    connector = GenericRestWorkspaceAdapter(
        _context(_configuration(auth_type="oauth2_client_credentials")),
        {"client_id": "id", "client_secret": "secret"},
        allowed_hosts_csv="api.example.com",
    )
    monkeypatch.setattr(connector, "_assert_public_dns", _no_dns_check)

    async def fake_token():
        return "issued-oauth-token"

    monkeypatch.setattr(connector, "_oauth2_access_token", fake_token)
    await connector.fetch("contacts", connector.context, limit=1)
    _, kwargs, _ = FakeAsyncClient.calls[-1]
    assert kwargs["headers"]["Authorization"] == "Bearer issued-oauth-token"