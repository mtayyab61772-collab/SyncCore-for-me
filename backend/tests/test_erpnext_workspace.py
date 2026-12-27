import json
from uuid import uuid4

import httpx
import pytest

from app.config import Settings
from app.connectors.erpnext_workspace import (
    DOCTYPE_FIELDS,
    ERPNextError,
    ERPNextWorkspaceAdapter,
    validate_erpnext_base_url,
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


def _context(*, connection_id=None, workspace_id=None, base_url="https://erp.example.com"):
    return ConnectionContext(
        connection_id=connection_id or uuid4(),
        workspace_id=workspace_id or uuid4(),
        provider="erpnext",
        external_account_id="erp.example.com",
        configuration={"base_url": base_url},
    )


def _adapter(handler, *, context=None):
    adapter = ERPNextWorkspaceAdapter(
        context or _context(),
        {"api_key": "api-key-123456", "api_secret": "api-secret-123456"},
        transport=httpx.MockTransport(handler),
    )

    async def public_dns():
        return None

    adapter._assert_public_dns = public_dns
    return adapter


def test_erpnext_base_url_requires_https_and_safe_public_dns_hostname():
    normalized, host = validate_erpnext_base_url("https://erp.example.com/frappe/")
    assert normalized == "https://erp.example.com/frappe"
    assert host == "erp.example.com"
    for value in (
        "http://erp.example.com",
        "https://user:password@erp.example.com",
        "https://erp.example.com:8443",
        "https://127.0.0.1",
        "https://localhost",
        "https://erp.example.com/a/../b",
        "https://erp.example.com/%2e%2e",
        "https://erp.example.com/?api_secret=secret",
    ):
        with pytest.raises(ERPNextError):
            validate_erpnext_base_url(value)


def test_erpnext_adapter_rejects_wrong_account_and_invalid_credentials():
    context = _context()
    wrong = ConnectionContext(
        connection_id=context.connection_id,
        workspace_id=context.workspace_id,
        provider="erpnext",
        external_account_id="other.example.com",
        configuration=context.configuration,
    )
    with pytest.raises(ERPNextError, match="must match"):
        ERPNextWorkspaceAdapter(
            wrong,
            {"api_key": "key", "api_secret": "secret"},
        )
    with pytest.raises(ERPNextError, match="api_secret"):
        ERPNextWorkspaceAdapter(context, {"api_key": "key"})
    with pytest.raises(ERPNextError, match="invalid characters"):
        ERPNextWorkspaceAdapter(
            context, {"api_key": "bad:key", "api_secret": "secret"}
        )


@pytest.mark.asyncio
async def test_erpnext_verification_uses_fixed_identity_get_and_token_auth():
    observed = {}

    async def handler(request: httpx.Request):
        observed["method"] = request.method
        observed["path"] = request.url.path
        observed["auth"] = request.headers["Authorization"]
        return httpx.Response(200, json={"message": "sync-bot@example.com"})

    adapter = _adapter(handler)
    assert isinstance(adapter, ReadConnector)
    result = await verify_workspace_connector("erpnext", adapter)
    assert result["connected"] is True
    assert result["account_id"] == "erp.example.com"
    assert observed == {
        "method": "GET",
        "path": "/api/method/frappe.auth.get_logged_user",
        "auth": "token api-key-123456:api-secret-123456",
    }


@pytest.mark.asyncio
async def test_erpnext_fetch_uses_allowlisted_doctype_and_offset_pagination():
    observed = []

    async def handler(request: httpx.Request):
        observed.append(request)
        assert request.method == "GET"
        assert request.url.raw_path.split(b"?", 1)[0] == b"/api/resource/Sales%20Order"
        assert request.headers["Authorization"] == "token api-key-123456:api-secret-123456"
        params = request.url.params
        assert int(params["limit_page_length"]) == 2
        assert json.loads(params["fields"]) == list(DOCTYPE_FIELDS["sales_order"][1])
        if params["limit_start"] == "0":
            return httpx.Response(
                200,
                json={"data": [{"name": "SO-1"}, {"name": "SO-2"}]},
            )
        return httpx.Response(200, json={"data": [{"name": "SO-3"}]})

    adapter = _adapter(handler)
    first = await adapter.fetch("sales_order", adapter.context, limit=2)
    assert [item["name"] for item in first.records] == ["SO-1", "SO-2"]
    assert first.has_more is True
    assert first.next_cursor == "2"
    second = await adapter.fetch(
        "sales_order", adapter.context, limit=2, cursor=first.next_cursor
    )
    assert [item["name"] for item in second.records] == ["SO-3"]
    assert second.has_more is False
    assert second.next_cursor is None
    assert second.metadata["doctype"] == "Sales Order"
    assert second.metadata["read_only"] is True
    assert len(observed) == 2


@pytest.mark.asyncio
async def test_erpnext_rejects_arbitrary_doctypes_bad_cursor_and_foreign_context():
    async def handler(_request: httpx.Request):
        return httpx.Response(200, json={"data": []})

    adapter = _adapter(handler)
    with pytest.raises(ERPNextError, match="allowlisted"):
        await adapter.fetch("Administrator", adapter.context)
    with pytest.raises(ERPNextError, match="decimal offset"):
        await adapter.fetch("product", adapter.context, cursor="../2")
    foreign = ConnectionContext(
        connection_id=adapter.context.connection_id,
        workspace_id=uuid4(),
        provider="erpnext",
        external_account_id=adapter.context.external_account_id,
        configuration=adapter.context.configuration,
    )
    with pytest.raises(ERPNextError, match="does not match"):
        await adapter.fetch("product", foreign)


@pytest.mark.asyncio
async def test_erpnext_rejects_redirect_errors_bad_shapes_and_large_responses():
    async def redirect(_request: httpx.Request):
        return httpx.Response(302, headers={"Location": "https://attacker.example/"})

    with pytest.raises(WorkspaceConnectorError, match="redirects are blocked"):
        await fetch_workspace_data("erpnext", _adapter(redirect), "product")

    async def error_shape(_request: httpx.Request):
        return httpx.Response(200, json={"exc": "private trace", "exc_type": "PermissionError"})

    with pytest.raises(WorkspaceConnectorError, match="rejected"):
        await fetch_workspace_data("erpnext", _adapter(error_shape), "product")

    async def wrong_array(_request: httpx.Request):
        return httpx.Response(200, json={"data": "not-a-list"})

    with pytest.raises(WorkspaceConnectorError, match="data array"):
        await fetch_workspace_data("erpnext", _adapter(wrong_array), "product")

    async def oversized(_request: httpx.Request):
        return httpx.Response(200, content=b"x" * (5 * 1024 * 1024 + 1))

    with pytest.raises(WorkspaceConnectorError, match="5 MiB safety limit"):
        await fetch_workspace_data("erpnext", _adapter(oversized), "product")


@pytest.mark.asyncio
async def test_erpnext_schema_discovery_does_not_return_or_persist_sample_values():
    async def handler(_request: httpx.Request):
        return httpx.Response(
            200,
            json={"data": [{
                "name": "ITEM-PRIVATE-001",
                "item_name": "Confidential Product",
                "standard_rate": 123.45,
                "custom_secret_field": "DO-NOT-STORE",
            }]},
        )

    adapter = _adapter(handler)
    result = await adapter.discover_schema("product", adapter.context)
    assert result["provider"] == "erpnext"
    assert result["doctype"] == "Item"
    assert result["entity_type"] == "product"
    assert result["sample_values_persisted"] is False
    serialized = str(result)
    assert "Confidential Product" not in serialized
    assert "123.45" not in serialized
    assert "DO-NOT-STORE" not in serialized
    paths = {field["path"] for field in result["fields"]}
    assert {"name", "item_name", "standard_rate"} <= paths


def test_erpnext_workspace_factory_and_registry():
    context = _context()
    connection = IntegrationConnection(
        id=context.connection_id,
        workspace_id=context.workspace_id,
        provider="erpnext",
        external_account_id="erp.example.com",
        configuration_json={"base_url": "https://erp.example.com"},
    )
    adapter = build_workspace_connector(
        connection,
        {"api_key": "workspace-api-key", "api_secret": "workspace-api-secret"},
        Settings(_env_file=None),
    )
    assert isinstance(adapter, ERPNextWorkspaceAdapter)
    assert adapter.provider == "erpnext"
    assert get_connector_registry().get("erpnext").implementation_status == "read_only"
    assert get_connector_registry().get("erpnext").multi_account_ready is True
    with pytest.raises(WorkspaceConnectorError, match="api_secret"):
        build_workspace_connector(
            connection,
            {"api_key": "api-key-only"},
            Settings(_env_file=None),
        )