"""Workspace-isolated, read-only WooCommerce REST API adapter.

The adapter accepts a store base URL and workspace-owned REST API keys. It
uses HTTPS Basic Auth, only sends GET requests, blocks redirects and private
network destinations, and never exposes a provider write method.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
from typing import Any, Mapping
from urllib.parse import urlsplit

import httpx

from app.core.connector_contracts import (
    ConnectionCheck,
    ConnectionContext,
    ConnectorPage,
)
from app.services.schema_discovery import discover_schema as infer_schema


class WooCommerceError(ValueError):
    """Safe configuration, network-policy or provider response error."""


_HOST_RE = re.compile(
    r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)"
    r"(?:\.(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?))*$"
)
_ENDPOINTS = {
    "product": "products",
    "products": "products",
    "order": "orders",
    "orders": "orders",
}


def validate_woocommerce_base_url(value: Any) -> tuple[str, str]:
    """Validate a store HTTPS origin/path; return normalized URL and hostname."""
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise WooCommerceError("A WooCommerce store base_url is required.")
    raw = value.strip()
    parsed = urlsplit(raw)
    host = (parsed.hostname or "").lower().rstrip(".")
    try:
        port = parsed.port
    except ValueError:
        raise WooCommerceError("WooCommerce base_url contains an invalid port.") from None
    if (
        parsed.scheme.lower() != "https"
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
        or parsed.query
        or parsed.fragment
        or (parsed.hostname or "").endswith(".")
        or "." not in host
        or host.endswith((".localhost", ".local", ".internal"))
        or not _HOST_RE.fullmatch(host)
    ):
        raise WooCommerceError(
            "WooCommerce base_url must be an HTTPS store URL with no credentials, query, fragment or non-default port."
        )
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise WooCommerceError("WooCommerce base_url must use a DNS hostname, not an IP address.")
    path = parsed.path.rstrip("/")
    if (
        "\\" in path
        or "%" in path
        or "//" in path
        or any(part in {".", ".."} for part in path.split("/"))
        or any(ord(ch) < 32 for ch in path)
    ):
        raise WooCommerceError("WooCommerce base_url contains an invalid path segment.")
    normalized = f"https://{host}" + path
    return normalized, host


class WooCommerceWorkspaceAdapter:
    """Read-only adapter for the WooCommerce REST API v3 for one workspace."""

    provider = "woocommerce"

    def __init__(
        self,
        context: ConnectionContext,
        credentials: Mapping[str, str],
        *,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.context = context
        self.base_url, self.host = validate_woocommerce_base_url(
            context.configuration.get("base_url")
        )
        if context.external_account_id:
            account_id = context.external_account_id.strip().lower()
            if account_id != self.host:
                raise WooCommerceError(
                    "WooCommerce external_account_id must match the store base_url hostname."
                )
        consumer_key = credentials.get("consumer_key", "")
        consumer_secret = credentials.get("consumer_secret", "")
        if not isinstance(consumer_key, str) or not consumer_key.strip():
            raise WooCommerceError("The WooCommerce connection is missing its consumer_key credential.")
        if not isinstance(consumer_secret, str) or not consumer_secret.strip():
            raise WooCommerceError("The WooCommerce connection is missing its consumer_secret credential.")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in consumer_key + consumer_secret):
            raise WooCommerceError("WooCommerce credentials contain invalid control characters.")
        self._auth = httpx.BasicAuth(consumer_key.strip(), consumer_secret.strip())
        self.timeout_seconds = max(3.0, min(float(timeout_seconds), 30.0))
        self._transport = transport

    def _assert_context(self, context: ConnectionContext) -> None:
        if (
            context.workspace_id != self.context.workspace_id
            or context.connection_id != self.context.connection_id
            or context.provider != self.provider
        ):
            raise WooCommerceError(
                "WooCommerce adapter context does not match the selected workspace connection."
            )

    async def _assert_public_dns(self) -> None:
        """Fail closed if an allowlisted store hostname resolves to a private address."""
        try:
            results = await asyncio.get_running_loop().getaddrinfo(
                self.host, 443, type=socket.SOCK_STREAM
            )
        except OSError:
            raise WooCommerceError("WooCommerce store hostname could not be resolved.") from None
        addresses = {
            item[4][0].split("%", 1)[0]
            for item in results
            if item and len(item) > 4 and item[4]
        }
        if not addresses:
            raise WooCommerceError("WooCommerce store hostname returned no addresses.")
        for raw in addresses:
            try:
                address = ipaddress.ip_address(raw)
            except ValueError:
                raise WooCommerceError("WooCommerce store hostname returned an invalid address.") from None
            if not address.is_global:
                raise WooCommerceError(
                    "WooCommerce store hostname resolves to a non-public network address and was blocked."
                )

    def _endpoint_url(self, entity_type: str) -> str:
        endpoint = _ENDPOINTS.get(entity_type)
        if endpoint is None:
            raise WooCommerceError("WooCommerce workspace reads support products and orders only.")
        return f"{self.base_url}/wp-json/wc/v3/{endpoint}"

    async def _get_page(self, entity_type: str, *, page: int, limit: int) -> tuple[list[dict[str, Any]], int | None, bool | None]:
        await self._assert_public_dns()
        url = self._endpoint_url(entity_type)
        maximum_response_bytes = 5 * 1024 * 1024
        body = bytearray()
        response_headers: httpx.Headers | None = None
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds,
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
            ) as client:
                async with client.stream(
                    "GET",
                    url,
                    params={"page": page, "per_page": limit},
                    auth=self._auth,
                    headers={"Accept": "application/json"},
                ) as response:
                    if 300 <= response.status_code < 400:
                        raise WooCommerceError("WooCommerce redirects are blocked by the connector security policy.")
                    if response.is_error:
                        raise WooCommerceError(f"WooCommerce REST API returned HTTP {response.status_code}.")
                    content_length = response.headers.get("Content-Length")
                    if content_length:
                        try:
                            declared_length = int(content_length)
                        except ValueError:
                            raise WooCommerceError("WooCommerce returned an invalid Content-Length header.") from None
                        if declared_length < 0 or declared_length > maximum_response_bytes:
                            raise WooCommerceError("WooCommerce response exceeded the 5 MiB safety limit.")
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > maximum_response_bytes:
                            raise WooCommerceError("WooCommerce response exceeded the 5 MiB safety limit.")
                        body.extend(chunk)
                    response_headers = response.headers
        except WooCommerceError:
            raise
        except httpx.HTTPError as exc:
            raise WooCommerceError(
                f"WooCommerce REST request failed ({type(exc).__name__})."
            ) from None
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise WooCommerceError("WooCommerce REST API returned invalid JSON.") from None
        if not isinstance(payload, list) or any(not isinstance(item, dict) for item in payload):
            raise WooCommerceError("WooCommerce REST response must be a JSON array of objects.")
        total_pages: int | None = None
        raw_total_pages = response_headers.get("X-WP-TotalPages") if response_headers else None
        if raw_total_pages is not None:
            try:
                total_pages = int(raw_total_pages)
            except ValueError:
                raise WooCommerceError("WooCommerce returned an invalid pagination header.") from None
            if total_pages < 0:
                raise WooCommerceError("WooCommerce returned an invalid pagination header.")
        link_header = response_headers.get("Link", "") if response_headers else ""
        link_has_next = bool(re.search(r";\s*rel\s*=\s*[\"']?next[\"']?(?:\s*,|\s*$)", link_header, re.IGNORECASE))
        return payload, total_pages, link_has_next if link_header else None

    async def verify_connection(self, context: ConnectionContext) -> ConnectionCheck:
        self._assert_context(context)
        # A one-row product GET validates the credentials without retrieving an
        # unbounded catalogue or reading store configuration/system diagnostics.
        await self._get_page("products", page=1, limit=1)
        return ConnectionCheck(
            connected=True,
            message="WooCommerce REST API credentials verified with a read-only product request.",
            account_name=self.host,
            account_id=self.host,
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
        bounded_limit = max(1, min(int(limit), 100))
        page = 1
        if cursor is not None:
            if not re.fullmatch(r"[1-9][0-9]{0,6}", cursor):
                raise WooCommerceError("WooCommerce page cursor must be a positive integer.")
            page = int(cursor)
        records, total_pages, link_has_next = await self._get_page(
            entity_type, page=page, limit=bounded_limit
        )
        if total_pages is not None:
            has_more = page < total_pages
        elif link_has_next is not None:
            has_more = link_has_next
        else:
            has_more = len(records) == bounded_limit
        next_cursor = str(page + 1) if has_more else None
        return ConnectorPage(
            records=tuple(records),
            next_cursor=next_cursor,
            has_more=has_more,
            metadata={
                "page": page,
                "per_page": bounded_limit,
                "total_pages": total_pages,
                "read_only": True,
            },
        )


    async def discover_schema(
        self,
        entity_type: str,
        context: ConnectionContext,
    ) -> Mapping[str, Any]:
        """Discover field structure from at most ten records; never return sample values."""
        page = await self.fetch(entity_type, context, limit=10)
        schema = infer_schema(
            list(page.records),
            entity_type=entity_type,
        )
        return {
            **schema,
            "provider": self.provider,
            "pagination_mode": "page",
            "has_more_records": page.has_more,
            "sample_values_persisted": False,
        }