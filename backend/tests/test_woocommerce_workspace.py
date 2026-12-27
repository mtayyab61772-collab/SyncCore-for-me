import base64
from uuid import uuid4

import httpx
import pytest

from app.connectors.woocommerce_workspace import (
    WooCommerceError,
    WooCommerceWorkspaceAdapter,
    validate_woocommerce_base_url,
)
from app.core.connector_contracts import ConnectionContext, ReadConnector
from app.core.connector_registry import get_connector_registry
from app.config import Settings
from app.models import IntegrationConnection
from app.services.workspace_connectors import (
    WorkspaceConnectorError,
    build_workspace_connector,
    fetch_workspace_data,
    verify_workspace_connector,
)


def _context(*, connection_id=None, workspace_id=None, base_url="https://store.example.com"):
    return ConnectionContext(
        connection_id=connection_id or uuid4(),
        workspace_id=workspace_id or uuid4(),
        provider="woocommerce",
        external_account_id="store.example.com",
        configuration={"base_url": base_url},
    )


def _adapter(handler, *, context=None):
    adapter = WooCommerceWorkspaceAdapter(
        context or _context(),
        {"consumer_key": "ck_test_workspace", "consumer_secret": "cs_test_secret"},
        transport=httpx.MockTransport(handler),
    )

    async def public_dns():
        return None

    adapter._assert_public_dns = public_dns
    return adapter


def test_woocommerce_base_url_requires_https_valid_host_and_safe_path():
    normalized, host = validate_woocommerce_base_url("https://store.example.com/shop/")
    assert normalized == "https://store.example.com/shop"
    assert host == "store.example.com"

    for value in (
        "http://store.example.com",
        "https://user:password@store.example.com",
        "https://store.example.com:8443",
        "https://127.0.0.1",
        "https://localhost",
        "https://store.example.com/a/../b",
        "https://store.example.com/%2e%2e",
        "https://store.example.com/?consumer_key=secret",
    ):
        with pytest.raises(WooCommerceError):
            validate_woocommerce_base_url(value)


def test_woocommerce_adapter_rejects_mismatched_account_and_missing_credentials():
    context = _context()
    wrong_account = ConnectionContext(
        connection_id=context.connection_id,
        workspace_id=context.workspace_id,
        provider="woocommerce",
        external_account_id="other.example.com",
        configuration=context.configuration,
    )
    with pytest.raises(WooCommerceError, match="must match"):
        WooCommerceWorkspaceAdapter(
            wrong_account,
            {"consumer_key": "ck", "consumer_secret": "cs"},
        )
    with pytest.raises(WooCommerceError, match="consumer_secret"):
        WooCommerceWorkspaceAdapter(
            context,
            {"consumer_key": "ck"},
        )


@pytest.mark.asyncio
async def test_woocommerce_products_use_workspace_basic_auth_and_pagination():
    seen = []

    async def handler(request: httpx.Request):
        seen.append(request)
        assert request.method == "GET"
        assert request.url.path == "/wp-json/wc/v3/products"
        expected = "Basic " + base64.b64encode(
            b"ck_test_workspace:cs_test_secret"
        ).decode("ascii")
        assert request.headers["Authorization"] == expected
        assert request.url.params["per_page"] == "2"
        page = request.url.params["page"]
        if page == "1":
            return httpx.Response(
                200,
                json=[{"id": 1}, {"id": 2}],
                headers={"X-WP-Total": "3", "X-WP-TotalPages": "2"},
            )
        return httpx.Response(
            200,
            json=[{"id": 3}],
            headers={"X-WP-Total": "3", "X-WP-TotalPages": "2"},
        )

    adapter = _adapter(handler)
    assert isinstance(adapter, ReadConnector)
    first = await adapter.fetch("products", adapter.context, limit=2)
    assert [row["id"] for row in first.records] == [1, 2]
    assert first.has_more is True
    assert first.next_cursor == "2"
    second = await adapter.fetch(
        "products", adapter.context, limit=2, cursor=first.next_cursor
    )
    assert [row["id"] for row in second.records] == [3]
    assert second.has_more is False
    assert second.next_cursor is None
    assert len(seen) == 2


@pytest.mark.asyncio
async def test_woocommerce_orders_clamp_limit_and_accept_link_pagination():
    observed = {}

    async def handler(request: httpx.Request):
        observed["path"] = request.url.path
        observed["per_page"] = request.url.params["per_page"]
        observed["page"] = request.url.params["page"]
        return httpx.Response(
            200,
            json=[{"id": 44}],
            headers={
                "Link": '<https://store.example.com/wp-json/wc/v3/orders?page=2>; rel="next"'
            },
        )

    adapter = _adapter(handler)
    page = await adapter.fetch("orders", adapter.context, limit=1000, cursor="1")
    assert observed == {
        "path": "/wp-json/wc/v3/orders",
        "per_page": "100",
        "page": "1",
    }
    assert page.has_more is True
    assert page.next_cursor == "2"
    assert page.metadata["read_only"] is True


@pytest.mark.asyncio
async def test_woocommerce_verification_is_a_bounded_product_get():
    observed = {}

    async def handler(request: httpx.Request):
        observed["method"] = request.method
        observed["path"] = request.url.path
        observed["per_page"] = request.url.params["per_page"]
        return httpx.Response(200, json=[] , headers={"X-WP-TotalPages": "0"})

    adapter = _adapter(handler)
    result = await verify_workspace_connector("woocommerce", adapter)
    assert result["connected"] is True
    assert result["account_id"] == "store.example.com"
    assert result["granted_scopes"] == []
    assert observed == {
        "method": "GET",
        "path": "/wp-json/wc/v3/products",
        "per_page": "1",
    }


@pytest.mark.asyncio
async def test_woocommerce_blocks_redirects_non_json_and_bad_pagination_headers():
    async def redirect(_request: httpx.Request):
        return httpx.Response(302, headers={"Location": "https://attacker.example/"})

    with pytest.raises(WorkspaceConnectorError, match="redirects are blocked"):
        await fetch_workspace_data("woocommerce", _adapter(redirect), "products")

    async def bad_json(_request: httpx.Request):
        return httpx.Response(200, content=b"not-json")

    with pytest.raises(WorkspaceConnectorError, match="invalid JSON"):
        await fetch_workspace_data("woocommerce", _adapter(bad_json), "products")

    async def bad_pagination(_request: httpx.Request):
        return httpx.Response(200, json=[], headers={"X-WP-TotalPages": "many"})

    with pytest.raises(WorkspaceConnectorError, match="pagination header"):
        await fetch_workspace_data(
            "woocommerce", _adapter(bad_pagination), "products"
        )


@pytest.mark.asyncio
async def test_woocommerce_rejects_unknown_entities_bad_cursors_and_cross_workspace_context():
    async def handler(_request: httpx.Request):
        return httpx.Response(200, json=[], headers={"X-WP-TotalPages": "0"})

    adapter = _adapter(handler)
    with pytest.raises(WooCommerceError, match="products and orders"):
        await adapter.fetch("customers", adapter.context)
    with pytest.raises(WooCommerceError, match="positive integer"):
        await adapter.fetch("products", adapter.context, cursor="../2")

    foreign_context = ConnectionContext(
        connection_id=adapter.context.connection_id,
        workspace_id=uuid4(),
        provider="woocommerce",
        external_account_id=adapter.context.external_account_id,
        configuration=adapter.context.configuration,
    )
    with pytest.raises(WooCommerceError, match="does not match"):
        await adapter.fetch("products", foreign_context)


def test_workspace_factory_registers_woocommerce_with_isolated_credentials():
    context = _context()
    connection = IntegrationConnection(
        id=context.connection_id,
        workspace_id=context.workspace_id,
        provider="woocommerce",
        external_account_id="store.example.com",
        configuration_json={"base_url": "https://store.example.com"},
    )
    adapter = build_workspace_connector(
        connection,
        {"consumer_key": "ck_workspace_a", "consumer_secret": "cs_workspace_a"},
        Settings(_env_file=None),
    )
    assert isinstance(adapter, WooCommerceWorkspaceAdapter)
    assert adapter.provider == "woocommerce"
    assert adapter.base_url == "https://store.example.com"
    assert get_connector_registry().get("woocommerce").implementation_status == "read_only"
    assert get_connector_registry().get("woocommerce").multi_account_ready is True
    with pytest.raises(WorkspaceConnectorError, match="consumer_key"):
        build_workspace_connector(
            connection,
            {"consumer_secret": "only-secret"},
            Settings(_env_file=None),
        )


@pytest.mark.asyncio
async def test_woocommerce_rejects_provider_response_over_five_mib():
    async def oversized(_request: httpx.Request):
        return httpx.Response(
            200,
            content=b"x" * (5 * 1024 * 1024 + 1),
            headers={"Content-Type": "application/json"},
        )

    with pytest.raises(WorkspaceConnectorError, match="5 MiB safety limit"):
        await fetch_workspace_data(
            "woocommerce", _adapter(oversized), "products"
        )


@pytest.mark.asyncio
async def test_woocommerce_schema_discovery_persists_only_field_structure():
    async def handler(_request: httpx.Request):
        return httpx.Response(
            200,
            json=[{
                "id": 991,
                "name": "Confidential Product Name",
                "price": "125.50",
                "metadata": [{"key": "warehouse_secret", "value": "Do not persist"}],
            }],
            headers={"X-WP-TotalPages": "1"},
        )

    adapter = _adapter(handler)
    schema = await adapter.discover_schema("products", adapter.context)
    assert schema["provider"] == "woocommerce"
    assert schema["entity_type"] == "products"
    assert schema["sample_count"] == 1
    assert schema["pagination_mode"] == "page"
    assert schema["sample_values_persisted"] is False
    paths = {field["path"] for field in schema["fields"]}
    assert {"id", "name", "price", "metadata[]", "metadata[].key", "metadata[].value"} <= paths
    serialized = str(schema)
    assert "Confidential Product Name" not in serialized
    assert "125.50" not in serialized
    assert "Do not persist" not in serialized