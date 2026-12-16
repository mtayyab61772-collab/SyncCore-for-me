[Reading 180 lines from start (total: 180 lines, 0 remaining)]

from typing import Any
from urllib.parse import quote, urlparse

import httpx

from app.config import Settings


class SAPAPIError(RuntimeError):
    pass


class SAPS4HANAConnector:
    """Read-only client for SAP's shared S/4HANA Cloud API sandbox."""

    RESOURCES = {
        "business-partners": ("API_BUSINESS_PARTNER", "A_BusinessPartner"),
        "products": ("API_PRODUCT_SRV", "A_Product"),
        "sales-orders": ("API_SALES_ORDER_SRV", "A_SalesOrder"),
        "material-stock": ("API_MATERIAL_STOCK_SRV", "A_MaterialStock"),
    }
    ALLOWED_EXPANDS = {
        "products": {"to_Description", "to_Plant", "to_ProductUnitsOfMeasure"},
        "business-partners": {"to_BusinessPartnerAddress", "to_BusinessPartnerRole"},
        "sales-orders": {"to_Item", "to_Partner"},
        "material-stock": {"to_MatlStkInAcctMod"},
    }
    MAX_TOP = 50
    WRITE_BLOCK_REASON = "PUBLIC_SANDBOX_READ_ONLY"
    FUTURE_WRITE_API_CANDIDATES = {
        "products": ["API_PRODUCT (OData V4)", "API_PRODUCT_SRV (OData V2; selected text entities)"],
        "business-partners": ["API_BUSINESS_PARTNER (OData V2)"],
        "sales-orders": ["API_SALES_ORDER_SRV (OData V2)"],
        "material-documents": ["API_MATERIAL_DOCUMENT (OData V4)"],
        "material-stock": [],
    }

    def get_capabilities(self) -> dict[str, Any]:
        """Describe what this sandbox connection can do without implying tenant write access."""
        return {
            "environment": "sap_business_accelerator_hub_public_sandbox",
            "environment_label": "Public SAP S/4HANA Cloud sandbox",
            "protocols": ["OData V2"],
            "read_access": {
                "available": True,
                "resources": list(self.RESOURCES),
                "max_records_per_collection_request": self.MAX_TOP,
            },
            "write_access": {
                "available": False,
                "enabled": False,
                "reason_code": self.WRITE_BLOCK_REASON,
                "reason": "The public SAP API sandbox is read-only for business-data writes. This is an environment restriction, not a failed connection.",
                "records_created": 0,
                "records_updated": 0,
                "records_deleted": 0,
            },
            "future_write_api_candidates": self.FUTURE_WRITE_API_CANDIDATES,
            "customer_tenant_required": True,
            "customer_tenant_write_authorization_verified": False,
            "note": "An API's documented write capability does not grant this application permission to write. A customer tenant, communication arrangement, authentication and scoped authorization must be verified separately.",
        }

    def __init__(self, settings: Settings):
        self.settings = settings

    def _headers(self) -> dict[str, str]:
        if not self.settings.sap_is_configured:
            raise SAPAPIError("SAP sandbox API key is not configured.")
        parsed = urlparse(self.settings.sap_sandbox_base_url)
        if parsed.scheme != "https" or parsed.hostname != "sandbox.api.sap.com" or parsed.path.rstrip("/") != "/s4hanacloud":
            raise SAPAPIError("Configured SAP base URL is not the approved public sandbox endpoint.")
        return {
            "APIKey": str(self.settings.sap_api_key),
            "Accept": "application/json",
        }

    async def get_collection(
        self,
        resource: str,
        *,
        top: int = 10,
        expand: str | None = None,
        order_by: str | None = None,
    ) -> dict[str, Any]:
        if resource not in self.RESOURCES:
            raise SAPAPIError("Unsupported SAP resource.")
        if expand:
            requested_expands = {part.strip() for part in expand.split(",") if part.strip()}
            if not requested_expands or not requested_expands.issubset(self.ALLOWED_EXPANDS.get(resource, set())):
                raise SAPAPIError("Unsupported expansion for SAP resource.")

        service, entity = self.RESOURCES[resource]
        url = (
            f"{self.settings.sap_sandbox_base_url}/sap/opu/odata/sap/"
            f"{quote(service, safe='_')}/{quote(entity, safe='_')}"
        )
        params: dict[str, Any] = {
            "$top": max(1, min(int(top), self.MAX_TOP)),
            "$format": "json",
        }
        if expand:
            params["$expand"] = expand
        if order_by:
            # Field names are restricted to simple OData identifiers, not expressions.
            if not order_by.replace("_", "").isalnum():
                raise SAPAPIError("Invalid SAP order-by field.")
            params["$orderby"] = order_by
        try:
            async with httpx.AsyncClient(timeout=self.settings.request_timeout_seconds) as client:
                response = await client.get(url, headers=self._headers(), params=params)
        except httpx.HTTPError as exc:
            raise SAPAPIError(f"SAP sandbox request failed ({type(exc).__name__}).") from None
        if response.is_error:
            raise SAPAPIError(f"SAP sandbox returned HTTP {response.status_code} for {resource}.")
        try:
            payload = response.json()
        except ValueError:
            raise SAPAPIError("SAP sandbox returned invalid JSON.") from None

        # SAP Gateway OData V2 typically wraps collections in d.results.
        data = payload.get("d", payload)
        if isinstance(data, dict) and isinstance(data.get("results"), list):
            records = data["results"]
            next_page = bool(data.get("__next"))
        elif isinstance(data, dict) and isinstance(data.get("value"), list):
            records = data["value"]
            next_page = bool(data.get("@odata.nextLink"))
        else:
            raise SAPAPIError("SAP returned an unexpected OData collection response.")
        return {
            "resource": resource,
            "count": len(records),
            "items": records,
            "mode": "read_only_sandbox",
            "sandbox": True,
            "read_only": True,
            "writes_supported": False,
            "pagination": {
                "next_page_available": next_page,
                "page_size": params["$top"],
            },
        }

    async def get_status(self) -> dict[str, Any]:
        if not self.settings.sap_is_configured:
            return {
                "configured": False,
                "connected": False,
                "sandbox": True,
                "read_only": True,
                "writes_supported": False,
                "message": "SAP sandbox API key is not configured.",
            }
        try:
            result = await self.get_collection("business-partners", top=1)
            return {
                "configured": True,
                "connected": True,
                "verified": True,
                "sandbox": True,
                "probe_resource": "business-partners",
                "sample_records_returned": result["count"],
                "mode": "read_only",
                "read_only": True,
                "writes_supported": False,
                "supported_resources": list(self.RESOURCES),
                "write_block_reason": "The shared SAP Business Accelerator Hub sandbox does not permit business-data writes.",
                "write_block_reason_code": self.WRITE_BLOCK_REASON,
                "capabilities": self.get_capabilities(),
            }
        except SAPAPIError as exc:
            return {
                "configured": True,
                "connected": False,
                "sandbox": True,
                "read_only": True,
                "writes_supported": False,
                "message": str(exc),
            }
