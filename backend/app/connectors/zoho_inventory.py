[Reading 70 lines from start (total: 70 lines, 0 remaining)]

from typing import Any

import httpx

from app.config import Settings


class ZohoInventoryAPIError(RuntimeError):
    pass


class ZohoInventoryConnector:
    """Zoho Inventory REST API connector using the OAuth refresh-token flow."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._access_token: str | None = None

    async def _get_access_token(self) -> str:
        if not self.settings.zoho_is_configured:
            raise ZohoInventoryAPIError("Zoho Inventory OAuth credentials are not configured.")
        token_url = self.settings.zoho_accounts_base_url.rstrip("/") + "/oauth/v2/token"
        data = {
            "refresh_token": self.settings.zoho_refresh_token,
            "client_id": self.settings.zoho_client_id,
            "client_secret": self.settings.zoho_client_secret,
            "grant_type": "refresh_token",
        }
        try:
            async with httpx.AsyncClient(timeout=self.settings.request_timeout_seconds) as client:
                response = await client.post(token_url, data=data)
        except httpx.HTTPError as exc:
            raise ZohoInventoryAPIError(
                f"Zoho OAuth request failed ({type(exc).__name__})."
            ) from None
        if response.is_error:
            raise ZohoInventoryAPIError(f"Zoho OAuth returned HTTP {response.status_code}.")
        payload = response.json()
        token = payload.get("access_token")
        if not token:
            raise ZohoInventoryAPIError("Zoho did not issue an access token.")
        self._access_token = token
        return token

    async def get_resource(
        self, resource: str, *, extra_params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        allowed = {"items", "contacts", "salesorders", "warehouses", "inventoryadjustments", "packages", "shipments"}
        if resource not in allowed:
            raise ZohoInventoryAPIError("Unsupported Zoho Inventory resource.")
        token = await self._get_access_token()
        params = {"organization_id": self.settings.zoho_organization_id}
        params.update(extra_params or {})
        url = f"{self.settings.zoho_api_base_url.rstrip('/')}/{resource}"
        try:
            async with httpx.AsyncClient(timeout=self.settings.request_timeout_seconds) as client:
                response = await client.get(
                    url,
                    params=params,
                    headers={"Authorization": f"Zoho-oauthtoken {token}"},
                )
        except httpx.HTTPError as exc:
            raise ZohoInventoryAPIError(
                f"Zoho Inventory request failed ({type(exc).__name__})."
            ) from None
        if response.is_error:
            raise ZohoInventoryAPIError(
                f"Zoho Inventory returned HTTP {response.status_code}."
            )
        return response.json()
