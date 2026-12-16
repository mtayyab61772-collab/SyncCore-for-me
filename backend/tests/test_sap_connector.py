[Reading 172 lines from start (total: 172 lines, 0 remaining)]

import httpx
import pytest

from app.config import Settings
from app.connectors.sap_s4hana import SAPAPIError, SAPS4HANAConnector


@pytest.mark.asyncio
async def test_sap_connector_reads_odata_v2_collection(monkeypatch):
    settings = Settings(_env_file=None, sap_api_key="test-key")
    connector = SAPS4HANAConnector(settings)
    observed = {}

    class FakeAsyncClient:
        def __init__(self, timeout):
            observed["timeout"] = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        async def get(self, url, headers, params):
            observed.update({
                "url": url,
                "api_key_header": headers.get("APIKey"),
                "params": params,
            })
            request = httpx.Request("GET", url)
            return httpx.Response(
                200,
                json={"d": {"results": [{"BusinessPartner": "1000"}]}},
                request=request,
            )

    monkeypatch.setattr("app.connectors.sap_s4hana.httpx.AsyncClient", FakeAsyncClient)
    result = await connector.get_collection("business-partners", top=1)
    assert result["count"] == 1
    assert result["items"][0]["BusinessPartner"] == "1000"
    assert observed["api_key_header"] == "test-key"
    assert observed["params"]["$top"] == 1
    assert result["writes_supported"] is False
    assert result["read_only"] is True
    assert result["sandbox"] is True


@pytest.mark.asyncio
async def test_sap_connector_reads_expanded_material_stock(monkeypatch):
    connector = SAPS4HANAConnector(Settings(_env_file=None, sap_api_key="test-key"))
    observed = {}

    class FakeAsyncClient:
        def __init__(self, timeout):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        async def get(self, url, headers, params):
            observed.update({"url": url, "params": params})
            request = httpx.Request("GET", url)
            return httpx.Response(
                200,
                json={
                    "d": {
                        "results": [{
                            "Material": "MAT-01",
                            "MaterialBaseUnit": "PC",
                            "to_MatlStkInAcctMod": {
                                "results": [{
                                    "Plant": "1010",
                                    "StorageLocation": "101A",
                                    "MatlWrhsStkQtyInMatlBaseUnit": "12.000",
                                }]
                            },
                        }]
                    }
                },
                request=request,
            )

    monkeypatch.setattr("app.connectors.sap_s4hana.httpx.AsyncClient", FakeAsyncClient)
    result = await connector.get_collection(
        "material-stock", top=2, expand="to_MatlStkInAcctMod", order_by="Material"
    )
    assert observed["url"].endswith("/API_MATERIAL_STOCK_SRV/A_MaterialStock")
    assert observed["params"]["$expand"] == "to_MatlStkInAcctMod"
    assert observed["params"]["$orderby"] == "Material"
    detail = result["items"][0]["to_MatlStkInAcctMod"]["results"][0]
    assert detail["MatlWrhsStkQtyInMatlBaseUnit"] == "12.000"
    assert result["writes_supported"] is False


@pytest.mark.asyncio
async def test_sap_connector_caps_collection_size(monkeypatch):
    connector = SAPS4HANAConnector(Settings(_env_file=None, sap_api_key="test-key"))
    observed = {}

    class FakeAsyncClient:
        def __init__(self, timeout):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        async def get(self, url, headers, params):
            observed["top"] = params["$top"]
            request = httpx.Request("GET", url)
            return httpx.Response(200, json={"d": {"results": []}}, request=request)

    monkeypatch.setattr("app.connectors.sap_s4hana.httpx.AsyncClient", FakeAsyncClient)
    await connector.get_collection("material-stock", top=999)
    assert observed["top"] == 50


@pytest.mark.asyncio
async def test_sap_connector_rejects_unknown_resource():
    connector = SAPS4HANAConnector(Settings(_env_file=None, sap_api_key="test-key"))
    with pytest.raises(SAPAPIError, match="Unsupported SAP resource"):
        await connector.get_collection("arbitrary-path")


@pytest.mark.asyncio
async def test_sap_connector_rejects_unsupported_expansion():
    connector = SAPS4HANAConnector(Settings(_env_file=None, sap_api_key="test-key"))
    with pytest.raises(SAPAPIError, match="Unsupported expansion"):
        await connector.get_collection("products", expand="anything")


@pytest.mark.asyncio
async def test_sap_connector_rejects_expansion_from_another_resource():
    connector = SAPS4HANAConnector(Settings(_env_file=None, sap_api_key="test-key"))
    with pytest.raises(SAPAPIError, match="Unsupported expansion"):
        await connector.get_collection("products", expand="to_BusinessPartnerAddress")


@pytest.mark.asyncio
async def test_sap_connector_rejects_orderby_expression():
    connector = SAPS4HANAConnector(Settings(_env_file=None, sap_api_key="test-key"))
    with pytest.raises(SAPAPIError, match="Invalid SAP order-by"):
        await connector.get_collection("products", order_by="Product desc;DELETE")


def test_sap_connector_refuses_to_send_sandbox_key_to_non_sandbox_host():
    settings = Settings(
        _env_file=None,
        sap_api_key="test-key",
        sap_sandbox_base_url="https://example.com/s4hanacloud",
    )
    connector = SAPS4HANAConnector(settings)
    with pytest.raises(SAPAPIError, match="not the approved public sandbox endpoint"):
        connector._headers()


def test_public_sandbox_capabilities_are_explicit_and_never_claim_write_access():
    connector = SAPS4HANAConnector(Settings(_env_file=None, sap_api_key="test-key"))
    capabilities = connector.get_capabilities()
    assert capabilities["environment"] == "sap_business_accelerator_hub_public_sandbox"
    assert capabilities["read_access"]["available"] is True
    assert set(capabilities["read_access"]["resources"]) == set(connector.RESOURCES)
    assert capabilities["write_access"]["available"] is False
    assert capabilities["write_access"]["enabled"] is False
    assert capabilities["write_access"]["reason_code"] == "PUBLIC_SANDBOX_READ_ONLY"
    assert capabilities["customer_tenant_write_authorization_verified"] is False
    assert capabilities["write_access"]["records_created"] == 0
