"""Workspace-isolated, read-only HubSpot CRM connector.

The adapter targets HubSpot's dated CRM Objects API and is intentionally
limited to contacts and companies. Access is fixed to api.hubapi.com, uses a
workspace-specific private-app bearer token, and exposes GET only.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
from typing import Any, Mapping

import httpx

from app.core.connector_contracts import ConnectionCheck, ConnectionContext, ConnectorPage
from app.services.schema_discovery import discover_schema as infer_schema


class HubSpotError(ValueError):
    """Safe HubSpot configuration, policy or API response error."""


HUBSPOT_API_ORIGIN = "https://api.hubapi.com"
HUBSPOT_API_VERSION = "2026-09"
_OBJECTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "contact": (
        "contacts",
        (
            "hs_object_id", "email", "firstname", "lastname", "phone",
            "mobilephone", "company", "jobtitle", "lifecyclestage",
            "createdate", "lastmodifieddate",
        ),
    ),
    "company": (
        "companies",
        (
            "hs_object_id", "name", "domain", "industry", "phone",
            "city", "state", "country", "website", "createdate",
            "hs_lastmodifieddate",
        ),
    ),
}


def validate_hubspot_portal_id(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{3,20}", value.strip()):
        raise HubSpotError("HubSpot external_account_id must be a numeric portal ID.")
    return value.strip()


class HubSpotWorkspaceAdapter:
    """HubSpot CRM read adapter bound to one workspace connection."""

    provider = "hubspot"

    def __init__(
        self,
        context: ConnectionContext,
        credentials: Mapping[str, str],
        *,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.context = context
        self.portal_id = validate_hubspot_portal_id(context.external_account_id)
        token = credentials.get("private_app_token", "")
        if not isinstance(token, str) or not token.strip():
            raise HubSpotError("The HubSpot connection is missing its private_app_token credential.")
        token = token.strip()
        if (
            len(token) > 4096
            or any(ord(ch) < 33 or ord(ch) == 127 for ch in token)
            or any(ch in token for ch in "\r\n")
        ):
            raise HubSpotError("HubSpot private-app token contains invalid characters.")
        self._authorization = "Bearer " + token
        self.timeout_seconds = max(3.0, min(float(timeout_seconds), 30.0))
        self._transport = transport

    def _assert_context(self, context: ConnectionContext) -> None:
        if (
            context.workspace_id != self.context.workspace_id
            or context.connection_id != self.context.connection_id
            or context.provider != self.provider
            or context.external_account_id != self.context.external_account_id
        ):
            raise HubSpotError(
                "HubSpot adapter context does not match the selected workspace connection."
            )

    async def _assert_public_dns(self) -> None:
        try:
            results = await asyncio.get_running_loop().getaddrinfo(
                "api.hubapi.com", 443, type=socket.SOCK_STREAM
            )
        except OSError:
            raise HubSpotError("HubSpot API hostname could not be resolved.") from None
        addresses = {
            item[4][0].split("%", 1)[0]
            for item in results
            if item and len(item) > 4 and item[4]
        }
        if not addresses:
            raise HubSpotError("HubSpot API hostname returned no addresses.")
        for raw in addresses:
            try:
                address = ipaddress.ip_address(raw)
            except ValueError:
                raise HubSpotError("HubSpot API hostname returned an invalid address.") from None
            if not address.is_global:
                raise HubSpotError(
                    "HubSpot API hostname resolved to a non-public network address and was blocked."
                )

    async def _get_page(
        self,
        entity_type: str,
        *,
        after: str | None = None,
        limit: int = 100,
    ) -> tuple[list[dict[str, Any]], str | None]:
        spec = _OBJECTS.get(entity_type)
        if spec is None:
            raise HubSpotError("HubSpot reads support contacts and companies only.")
        await self._assert_public_dns()
        object_name, properties = spec
        bounded_limit = max(1, min(int(limit), 100))
        params = {
            "limit": str(bounded_limit),
            "properties": ",".join(properties),
        }
        if after is not None:
            if not re.fullmatch(r"[0-9]{1,20}", after):
                raise HubSpotError("HubSpot pagination cursor must be a numeric record ID.")
            params["after"] = after
        path = f"/crm/objects/{HUBSPOT_API_VERSION}/{object_name}"
        body = bytearray()
        max_bytes = 5 * 1024 * 1024
        headers: httpx.Headers | None = None
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds,
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
            ) as client:
                async with client.stream(
                    "GET",
                    HUBSPOT_API_ORIGIN + path,
                    params=params,
                    headers={
                        "Accept": "application/json",
                        "Authorization": self._authorization,
                    },
                ) as response:
                    if 300 <= response.status_code < 400:
                        raise HubSpotError("HubSpot redirects are blocked by the connector security policy.")
                    if response.is_error:
                        raise HubSpotError(f"HubSpot CRM API returned HTTP {response.status_code}.")
                    content_length = response.headers.get("Content-Length")
                    if content_length:
                        try:
                            declared_length = int(content_length)
                        except ValueError:
                            raise HubSpotError("HubSpot returned an invalid Content-Length header.") from None
                        if declared_length < 0 or declared_length > max_bytes:
                            raise HubSpotError("HubSpot response exceeded the 5 MiB safety limit.")
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > max_bytes:
                            raise HubSpotError("HubSpot response exceeded the 5 MiB safety limit.")
                        body.extend(chunk)
                    headers = response.headers
        except HubSpotError:
            raise
        except httpx.HTTPError as exc:
            raise HubSpotError(
                f"HubSpot CRM request failed ({type(exc).__name__})."
            ) from None
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise HubSpotError("HubSpot CRM API returned invalid JSON.") from None
        if not isinstance(payload, dict):
            raise HubSpotError("HubSpot CRM response must be a JSON object.")
        results = payload.get("results")
        if not isinstance(results, list) or any(not isinstance(row, dict) for row in results):
            raise HubSpotError("HubSpot CRM response must contain a results array of objects.")
        next_after = None
        paging = payload.get("paging")
        if paging is not None:
            if not isinstance(paging, dict):
                raise HubSpotError("HubSpot returned an invalid pagination object.")
            next_data = paging.get("next")
            if next_data is not None:
                if not isinstance(next_data, dict):
                    raise HubSpotError("HubSpot returned an invalid next-page cursor.")
                next_after = next_data.get("after")
                if next_after is not None and (
                    not isinstance(next_after, (str, int))
                    or not re.fullmatch(r"[0-9]{1,20}", str(next_after))
                ):
                    raise HubSpotError("HubSpot returned an invalid next-page cursor.")
                if next_after is not None:
                    next_after = str(next_after)
        return results, next_after

    async def verify_connection(self, context: ConnectionContext) -> ConnectionCheck:
        self._assert_context(context)
        # Verify both read scopes used by this connector.
        await self._get_page("contact", limit=1)
        await self._get_page("company", limit=1)
        return ConnectionCheck(
            connected=True,
            message="HubSpot private-app token verified with read-only contacts and companies requests.",
            account_name=f"HubSpot portal {self.portal_id}",
            account_id=self.portal_id,
            granted_scopes=(),
        )

    async def fetch(
        self,
        entity_type: str,
        context: ConnectionContext,
        *,
        cursor: str | None = None,
        limit: int = 100,
    ) -> ConnectorPage:
        self._assert_context(context)
        records, next_after = await self._get_page(
            entity_type,
            after=cursor,
            limit=max(1, min(int(limit), 100)),
        )
        return ConnectorPage(
            records=tuple(records),
            next_cursor=next_after,
            has_more=next_after is not None,
            metadata={
                "object_type": _OBJECTS[entity_type][0],
                "limit": max(1, min(int(limit), 100)),
                "pagination_mode": "after",
                "read_only": True,
            },
        )

    async def discover_schema(
        self,
        entity_type: str,
        context: ConnectionContext,
    ) -> Mapping[str, Any]:
        self._assert_context(context)
        records, next_after = await self._get_page(entity_type, limit=10)
        schema = infer_schema(records, entity_type=entity_type)
        return {
            **schema,
            "provider": self.provider,
            "object_type": _OBJECTS[entity_type][0],
            "pagination_mode": "after",
            "has_more_records": next_after is not None,
            "sample_values_persisted": False,
        }