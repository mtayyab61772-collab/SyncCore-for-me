import json
from uuid import uuid4

import httpx
import pytest

from app.config import Settings
from app.connectors.hubspot_workspace import (
    HUBSPOT_API_VERSION,
    HubSpotError,
    HubSpotWorkspaceAdapter,
    validate_hubspot_portal_id,
)
from app.core.connector_contracts import ConnectionContext, ReadConnector
from app.core.connector_registry import get_connector_registry
from app.models import IntegrationConnection
from app.services.workspace_connectors import (
    WorkspaceConnectorError,
    build_workspace_connector,
    fetch_workspace_data,
    verify_workspace_connector,
)


def _context(*, connection_id=None, workspace_id=None, portal_id="12345678"):
    return ConnectionContext(
        connection_id=connection_id or uuid4(),
        workspace_id=workspace_id or uuid4(),
        provider="hubspot",
        external_account_id=portal_id,
        configuration={},
    )


def _adapter(handler, *, context=None):
    adapter = HubSpotWorkspaceAdapter(
        context or _context(),
        {"private_app_token": "pat-test-private-app-token"},
        transport=httpx.MockTransport(handler),
    )

    async def public_dns():
        return None

    adapter._assert_public_dns = public_dns
    return adapter


def test_hubspot_portal_id_and_token_validation():
    assert validate_hubspot_portal_id("12345678") == "12345678"
    for value in ("", "12", "abc123", "123/abc", "1" * 21, None):
        with pytest.raises(HubSpotError):
            validate_hubspot_portal_id(value)
    with pytest.raises(HubSpotError, match="private_app_token"):
        HubSpotWorkspaceAdapter(_context(), {})
    with pytest.raises(HubSpotError, match="invalid characters"):
        HubSpotWorkspaceAdapter(
            _context(), {"private_app_token": "bad\ntoken"}
        )


@pytest.mark.asyncio
async def test_hubspot_verification_checks_both_read_scopes_with_bearer_token():
    seen = []

    async def handler(request: httpx.Request):
        seen.append(request)
        assert request.method == "GET"
        assert request.headers["Authorization"] == "Bearer pat-test-private-app-token"
        assert request.url.params["limit"] == "1"
        if "contacts" in request.url.path:
            return httpx.Response(200, json={"results": []})
        return httpx.Response(200, json={"results": []})

    adapter = _adapter(handler)
    assert isinstance(adapter, ReadConnector)
    result = await verify_workspace_connector("hubspot", adapter)
    assert result["connected"] is True
    assert result["account_id"] == "12345678"
    assert len(seen) == 2
    assert {request.url.path.rsplit("/", 1)[-1] for request in seen} == {
        "contacts", "companies"
    }


@pytest.mark.asyncio
async def test_hubspot_contacts_use_dated_api_properties_and_after_cursor():
    seen = []

    async def handler(request: httpx.Request):
        seen.append(request)
        assert request.method == "GET"
        assert request.url.path == f"/crm/objects/{HUBSPOT_API_VERSION}/contacts"
        assert request.headers["Authorization"] == "Bearer pat-test-private-app-token"
        assert request.url.params["limit"] == "2"
        properties = request.url.params["properties"].split(",")
        assert {"email", "firstname", "lastname", "hs_object_id"} <= set(properties)
        if len(seen) == 1:
            assert "after" not in request.url.params
            return httpx.Response(
                200,
                json={
                    "results": [{"id": "1", "properties": {"email": "a@example.com"}}],
                    "paging": {"next": {"after": "2", "link": "https://api.hubapi.com/ignored"}},
                },
            )
        assert request.url.params["after"] == "2"
        return httpx.Response(200, json={"results": [{"id": "2", "properties": {}}]})

    adapter = _adapter(handler)
    first = await adapter.fetch("contact", adapter.context, limit=2)
    assert first.has_more is True
    assert first.next_cursor == "2"
    assert first.records[0]["id"] == "1"
    second = await adapter.fetch(
        "contact", adapter.context, limit=2, cursor=first.next_cursor
    )
    assert second.has_more is False
    assert second.next_cursor is None
    assert second.records[0]["id"] == "2"
    assert second.metadata["read_only"] is True
    assert len(seen) == 2


@pytest.mark.asyncio
async def test_hubspot_companies_clamp_limit_and_return_company_properties():
    observed = {}

    async def handler(request: httpx.Request):
        observed["path"] = request.url.path
        observed["limit"] = request.url.params["limit"]
        observed["properties"] = request.url.params["properties"]
        return httpx.Response(200, json={"results": []})

    adapter = _adapter(handler)
    page = await adapter.fetch("company", adapter.context, limit=10000)
    assert observed["path"].endswith("/companies")
    assert observed["limit"] == "100"
    assert "domain" in observed["properties"]
    assert page.has_more is False


@pytest.mark.asyncio
async def test_hubspot_rejects_deals_invalid_cursor_and_foreign_workspace():
    async def handler(_request: httpx.Request):
        return httpx.Response(200, json={"results": []})

    adapter = _adapter(handler)
    with pytest.raises(HubSpotError, match="contacts and companies"):
        await adapter.fetch("deal", adapter.context)
    with pytest.raises(HubSpotError, match="numeric record ID"):
        await adapter.fetch("contact", adapter.context, cursor="../2")

    foreign_context = ConnectionContext(
        connection_id=adapter.context.connection_id,
        workspace_id=uuid4(),
        provider="hubspot",
        external_account_id=adapter.context.external_account_id,
        configuration={},
    )
    with pytest.raises(HubSpotError, match="does not match"):
        await adapter.fetch("contact", foreign_context)


@pytest.mark.asyncio
async def test_hubspot_blocks_redirects_bad_response_and_oversized_body():
    async def redirect(_request: httpx.Request):
        return httpx.Response(302, headers={"Location": "https://attacker.example/"})

    with pytest.raises(WorkspaceConnectorError, match="redirects are blocked"):
        await fetch_workspace_data("hubspot", _adapter(redirect), "contact")

    async def invalid_shape(_request: httpx.Request):
        return httpx.Response(200, json={"results": "not-a-list"})

    with pytest.raises(WorkspaceConnectorError, match="results array"):
        await fetch_workspace_data("hubspot", _adapter(invalid_shape), "contact")

    async def oversized(_request: httpx.Request):
        return httpx.Response(200, content=b"x" * (5 * 1024 * 1024 + 1))

    with pytest.raises(WorkspaceConnectorError, match="5 MiB safety limit"):
        await fetch_workspace_data("hubspot", _adapter(oversized), "contact")


@pytest.mark.asyncio
async def test_hubspot_schema_discovery_never_persists_sample_values():
    async def handler(_request: httpx.Request):
        return httpx.Response(
            200,
            json={
                "results": [{
                    "id": "789",
                    "properties": {
                        "email": "private-person@example.com",
                        "firstname": "Confidential",
                        "lastname": "Contact",
                        "hs_object_id": "789",
                        "custom_private": "DO-NOT-PERSIST",
                    },
                }]
            },
        )

    adapter = _adapter(handler)
    result = await adapter.discover_schema("contact", adapter.context)
    assert result["provider"] == "hubspot"
    assert result["entity_type"] == "contact"
    assert result["object_type"] == "contacts"
    assert result["sample_values_persisted"] is False
    text = str(result)
    assert "private-person@example.com" not in text
    assert "Confidential" not in text
    assert "DO-NOT-PERSIST" not in text
    paths = {field["path"] for field in result["fields"]}
    assert {"id", "properties", "properties.email"} <= paths


def test_hubspot_workspace_factory_and_registry():
    context = _context()
    connection = IntegrationConnection(
        id=context.connection_id,
        workspace_id=context.workspace_id,
        provider="hubspot",
        external_account_id="12345678",
        configuration_json={},
    )
    adapter = build_workspace_connector(
        connection,
        {"private_app_token": "pat-workspace-private-app"},
        Settings(_env_file=None),
    )
    assert isinstance(adapter, HubSpotWorkspaceAdapter)
    assert adapter.provider == "hubspot"
    manifest = get_connector_registry().get("hubspot")
    assert manifest.implementation_status == "read_only"
    assert manifest.supported_entities == ("contact", "company")
    assert manifest.multi_account_ready is True
    with pytest.raises(WorkspaceConnectorError, match="private_app_token"):
        build_workspace_connector(connection, {}, Settings(_env_file=None))