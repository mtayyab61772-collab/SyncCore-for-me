import json
from uuid import uuid4

import httpx
import pytest

from app.config import Settings
from app.connectors.salesforce_workspace import (
    SALESFORCE_API_BASE,
    SALESFORCE_API_VERSION,
    SalesforceError,
    SalesforceWorkspaceAdapter,
    validate_salesforce_instance_url,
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


def _context(*, connection_id=None, workspace_id=None, instance_url="https://acme.my.salesforce.com"):
    return ConnectionContext(
        connection_id=connection_id or uuid4(),
        workspace_id=workspace_id or uuid4(),
        provider="salesforce",
        external_account_id="acme.my.salesforce.com",
        configuration={"instance_url": instance_url},
    )


def _adapter(handler, *, context=None):
    adapter = SalesforceWorkspaceAdapter(
        context or _context(),
        {"access_token": "00Dxx0000000000!test-access-token"},
        transport=httpx.MockTransport(handler),
    )

    async def public_dns():
        return None

    adapter._assert_public_dns = public_dns
    return adapter


def test_salesforce_instance_url_requires_https_salesforce_domain():
    normalized, host = validate_salesforce_instance_url(
        "https://acme.my.salesforce.com/"
    )
    assert normalized == "https://acme.my.salesforce.com"
    assert host == "acme.my.salesforce.com"
    for value in (
        "http://acme.my.salesforce.com",
        "https://user:pass@acme.my.salesforce.com",
        "https://acme.my.salesforce.com:8443",
        "https://127.0.0.1",
        "https://localhost",
        "https://attacker.example.com",
        "https://acme.my.salesforce.com/path",
        "https://acme.my.salesforce.com/?token=secret",
    ):
        with pytest.raises(SalesforceError):
            validate_salesforce_instance_url(value)


def test_salesforce_requires_token_and_exact_instance_account_binding():
    with pytest.raises(SalesforceError, match="access_token"):
        SalesforceWorkspaceAdapter(_context(), {})
    context = _context()
    wrong = ConnectionContext(
        connection_id=context.connection_id,
        workspace_id=context.workspace_id,
        provider="salesforce",
        external_account_id="other.my.salesforce.com",
        configuration=context.configuration,
    )
    with pytest.raises(SalesforceError, match="must match"):
        SalesforceWorkspaceAdapter(
            wrong,
            {"access_token": "test-token"},
        )


@pytest.mark.asyncio
async def test_salesforce_verify_uses_fixed_version_root_and_bearer_token():
    observed = {}

    async def handler(request: httpx.Request):
        observed["method"] = request.method
        observed["path"] = request.url.path
        observed["authorization"] = request.headers["Authorization"]
        return httpx.Response(
            200,
            json={
                "sobjects": f"{SALESFORCE_API_BASE}/sobjects",
                "query": f"{SALESFORCE_API_BASE}/query",
            },
        )

    adapter = _adapter(handler)
    assert isinstance(adapter, ReadConnector)
    result = await verify_workspace_connector("salesforce", adapter)
    assert result["connected"] is True
    assert result["account_id"] == "acme.my.salesforce.com"
    assert observed == {
        "method": "GET",
        "path": f"{SALESFORCE_API_BASE}/",
        "authorization": "Bearer 00Dxx0000000000!test-access-token",
    }


@pytest.mark.asyncio
async def test_salesforce_contact_query_uses_static_soql_and_validated_next_records_url():
    seen = []

    async def handler(request: httpx.Request):
        seen.append(request)
        assert request.method == "GET"
        assert request.headers["Authorization"].startswith("Bearer ")
        if len(seen) == 1:
            assert request.url.path == f"{SALESFORCE_API_BASE}/query"
            query = request.url.params["q"]
            assert query.startswith("SELECT Id,FirstName,LastName,Name,Email")
            assert " FROM Contact ORDER BY Id LIMIT 2" in query
            assert "DROP" not in query
            return httpx.Response(
                200,
                json={
                    "totalSize": 3,
                    "done": False,
                    "records": [{"Id": "003A"}],
                    "nextRecordsUrl": f"{SALESFORCE_API_BASE}/query/01gTestLocator-2000",
                },
            )
        assert request.url.path == f"{SALESFORCE_API_BASE}/query/01gTestLocator-2000"
        assert len(request.url.params) == 0
        return httpx.Response(
            200,
            json={"totalSize": 3, "done": True, "records": [{"Id": "003B"}]},
        )

    adapter = _adapter(handler)
    first = await adapter.fetch("contact", adapter.context, limit=2)
    assert first.records[0]["Id"] == "003A"
    assert first.has_more is True
    assert first.next_cursor.endswith("01gTestLocator-2000")
    second = await adapter.fetch(
        "contact", adapter.context, limit=2, cursor=first.next_cursor
    )
    assert second.records[0]["Id"] == "003B"
    assert second.has_more is False
    assert second.next_cursor is None
    assert second.metadata["read_only"] is True
    assert len(seen) == 2


@pytest.mark.asyncio
async def test_salesforce_account_query_clamps_limit_and_selects_allowlisted_fields():
    observed = {}

    async def handler(request: httpx.Request):
        observed["query"] = request.url.params["q"]
        return httpx.Response(
            200,
            json={"totalSize": 0, "done": True, "records": []},
        )

    adapter = _adapter(handler)
    page = await adapter.fetch("company", adapter.context, limit=10000)
    assert " FROM Account ORDER BY Id LIMIT 100" in observed["query"]
    assert "BillingCity" in observed["query"]
    assert page.has_more is False
    assert page.metadata["sobject"] == "Account"


@pytest.mark.asyncio
async def test_salesforce_describe_schema_contains_allowlisted_field_metadata_only():
    async def handler(request: httpx.Request):
        assert request.url.path == f"{SALESFORCE_API_BASE}/sobjects/Contact/describe"
        return httpx.Response(
            200,
            json={
                "fields": [
                    {"name": "Id", "type": "id", "label": "Contact ID", "nillable": False},
                    {"name": "Email", "type": "email", "label": "Email", "nillable": True},
                    {"name": "Secret_Field__c", "type": "string", "label": "Private Secret"},
                ]
            },
        )

    adapter = _adapter(handler)
    schema = await adapter.discover_schema("contact", adapter.context)
    assert schema["provider"] == "salesforce"
    assert schema["sobject"] == "Contact"
    assert schema["schema_version"] == f"salesforce-rest-{SALESFORCE_API_VERSION}"
    assert schema["sample_count"] == 0
    assert schema["sample_values_persisted"] is False
    assert schema["field_count"] == 2
    assert {item["path"] for item in schema["fields"]} == {"Id", "Email"}
    assert "Private Secret" not in str(schema)


@pytest.mark.asyncio
async def test_salesforce_rejects_unknown_entity_invalid_cursor_and_foreign_context():
    async def handler(_request: httpx.Request):
        return httpx.Response(
            200,
            json={"totalSize": 0, "done": True, "records": []},
        )

    adapter = _adapter(handler)
    with pytest.raises(SalesforceError, match="Contact and Account"):
        await adapter.fetch("deal", adapter.context)
    with pytest.raises(SalesforceError, match="cursor is invalid"):
        await adapter.fetch("contact", adapter.context, cursor="https://evil.example/path")
    foreign = ConnectionContext(
        connection_id=adapter.context.connection_id,
        workspace_id=uuid4(),
        provider="salesforce",
        external_account_id=adapter.context.external_account_id,
        configuration=adapter.context.configuration,
    )
    with pytest.raises(SalesforceError, match="does not match"):
        await adapter.fetch("contact", foreign)


@pytest.mark.asyncio
async def test_salesforce_rejects_bad_next_records_url_redirects_shapes_and_large_body():
    async def bad_cursor(_request: httpx.Request):
        return httpx.Response(
            200,
            json={
                "totalSize": 20,
                "done": False,
                "records": [],
                "nextRecordsUrl": "https://attacker.example/query/locator",
            },
        )

    with pytest.raises(WorkspaceConnectorError, match="invalid nextRecordsUrl"):
        await fetch_workspace_data("salesforce", _adapter(bad_cursor), "contact")

    async def redirect(_request: httpx.Request):
        return httpx.Response(302, headers={"Location": "https://attacker.example/"})

    with pytest.raises(WorkspaceConnectorError, match="redirects are blocked"):
        await fetch_workspace_data("salesforce", _adapter(redirect), "contact")

    async def bad_shape(_request: httpx.Request):
        return httpx.Response(200, json={"done": True, "records": "not-an-array"})

    with pytest.raises(WorkspaceConnectorError, match="records array"):
        await fetch_workspace_data("salesforce", _adapter(bad_shape), "contact")

    async def oversized(_request: httpx.Request):
        return httpx.Response(200, content=b"x" * (5 * 1024 * 1024 + 1))

    with pytest.raises(WorkspaceConnectorError, match="5 MiB safety limit"):
        await fetch_workspace_data("salesforce", _adapter(oversized), "contact")


def test_salesforce_workspace_factory_and_registry():
    context = _context()
    connection = IntegrationConnection(
        id=context.connection_id,
        workspace_id=context.workspace_id,
        provider="salesforce",
        external_account_id="acme.my.salesforce.com",
        configuration_json={"instance_url": "https://acme.my.salesforce.com"},
    )
    adapter = build_workspace_connector(
        connection,
        {"access_token": "workspace-oauth-access-token"},
        Settings(_env_file=None),
    )
    assert isinstance(adapter, SalesforceWorkspaceAdapter)
    manifest = get_connector_registry().get("salesforce")
    assert manifest.implementation_status == "read_only"
    assert manifest.supported_entities == ("contact", "company")
    assert manifest.multi_account_ready is True
    with pytest.raises(WorkspaceConnectorError, match="access_token"):
        build_workspace_connector(connection, {}, Settings(_env_file=None))