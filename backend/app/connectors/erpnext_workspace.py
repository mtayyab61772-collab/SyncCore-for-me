"""Workspace-isolated, read-only ERPNext/Frappe REST API adapter.

Only a fixed allowlist of ERPNext DocTypes is reachable. This adapter uses
workspace-owned API key/secret credentials, GET-only resource reads and one
fixed identity-check method. It never accepts arbitrary URLs or RPC methods.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
from typing import Any, Mapping
from urllib.parse import quote, urlsplit

import httpx

from app.core.connector_contracts import ConnectionCheck, ConnectionContext, ConnectorPage
from app.services.schema_discovery import discover_schema as infer_schema


class ERPNextError(ValueError):
    """Safe connection, policy or provider response error."""


# Explicit Frappe DocType allowlist with bounded, useful fields for mapping.
# Child DocTypes are intentionally excluded; parent documents may contain
# child-table arrays (for example Sales Order.items).
DOCTYPE_FIELDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "product": ("Item", (
        "name", "item_code", "item_name", "item_group", "description", "stock_uom",
        "is_stock_item", "standard_rate", "disabled", "modified", "creation",
    )),
    "contact": ("Contact", (
        "name", "first_name", "middle_name", "last_name", "full_name",
        "email_id", "phone", "mobile_no", "company_name", "is_primary_contact", "modified",
    )),
    "company": ("Company", (
        "name", "company_name", "abbr", "default_currency", "country", "domain", "modified",
    )),
    "customer": ("Customer", (
        "name", "customer_name", "customer_type", "customer_group", "territory",
        "customer_primary_address", "mobile_no", "email_id", "disabled", "modified",
    )),
    "supplier": ("Supplier", (
        "name", "supplier_name", "supplier_type", "supplier_group", "country",
        "supplier_primary_address", "mobile_no", "email_id", "disabled", "modified",
    )),
    "address": ("Address", (
        "name", "address_title", "address_type", "address_line1", "address_line2",
        "city", "state", "pincode", "country", "email_id", "phone", "modified",
    )),
    "location": ("Warehouse", (
        "name", "warehouse_name", "parent_warehouse", "company", "is_group",
        "disabled", "modified",
    )),
    "warehouse": ("Warehouse", (
        "name", "warehouse_name", "parent_warehouse", "company", "is_group",
        "disabled", "modified",
    )),
    "inventory_balance": ("Bin", (
        "name", "item_code", "warehouse", "actual_qty", "reserved_qty",
        "ordered_qty", "planned_qty", "projected_qty", "modified",
    )),
    "sales_order": ("Sales Order", (
        "name", "customer", "customer_name", "transaction_date", "delivery_date",
        "status", "currency", "grand_total", "rounded_total", "company", "items", "modified",
    )),
    "purchase_order": ("Purchase Order", (
        "name", "supplier", "supplier_name", "transaction_date", "schedule_date",
        "status", "currency", "grand_total", "company", "items", "modified",
    )),
    "shipment": ("Delivery Note", (
        "name", "customer", "customer_name", "posting_date", "status",
        "company", "items", "modified",
    )),
    "invoice": ("Sales Invoice", (
        "name", "customer", "customer_name", "posting_date", "due_date", "status",
        "currency", "grand_total", "outstanding_amount", "company", "items", "modified",
    )),
    "payment": ("Payment Entry", (
        "name", "payment_type", "party_type", "party", "posting_date", "paid_amount",
        "received_amount", "paid_from", "paid_to", "status", "company", "modified",
    )),
    "employee": ("Employee", (
        "name", "employee_name", "first_name", "last_name", "company", "department",
        "designation", "employment_type", "status", "date_of_joining", "modified",
    )),
}

_HOST_RE = re.compile(
    r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)"
    r"(?:\.(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?))*$"
)


def validate_erpnext_base_url(value: Any) -> tuple[str, str]:
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise ERPNextError("An ERPNext site base_url is required.")
    parsed = urlsplit(value.strip())
    host = (parsed.hostname or "").lower().rstrip(".")
    try:
        port = parsed.port
    except ValueError:
        raise ERPNextError("ERPNext base_url contains an invalid port.") from None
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
        raise ERPNextError(
            "ERPNext base_url must be an HTTPS site URL with no credentials, query, fragment or non-default port."
        )
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ERPNextError("ERPNext base_url must use a DNS hostname, not an IP address.")
    path = parsed.path.rstrip("/")
    if (
        "\\" in path
        or "%" in path
        or "//" in path
        or any(part in {".", ".."} for part in path.split("/"))
        or any(ord(ch) < 32 for ch in path)
    ):
        raise ERPNextError("ERPNext base_url contains an invalid path segment.")
    return f"https://{host}" + path, host


class ERPNextWorkspaceAdapter:
    provider = "erpnext"

    def __init__(
        self,
        context: ConnectionContext,
        credentials: Mapping[str, str],
        *,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.context = context
        self.base_url, self.host = validate_erpnext_base_url(
            context.configuration.get("base_url")
        )
        if context.external_account_id:
            if context.external_account_id.strip().lower() != self.host:
                raise ERPNextError(
                    "ERPNext external_account_id must match the site base_url hostname."
                )
        api_key = credentials.get("api_key", "")
        api_secret = credentials.get("api_secret", "")
        if not isinstance(api_key, str) or not api_key.strip():
            raise ERPNextError("The ERPNext connection is missing its api_key credential.")
        if not isinstance(api_secret, str) or not api_secret.strip():
            raise ERPNextError("The ERPNext connection is missing its api_secret credential.")
        if (
            len(api_key.strip()) > 256
            or len(api_secret.strip()) > 512
            or any(ord(ch) < 33 or ord(ch) == 127 or ch == ":" for ch in api_key + api_secret)
        ):
            raise ERPNextError("ERPNext API credentials contain invalid characters.")
        self._authorization = f"token {api_key.strip()}:{api_secret.strip()}"
        self.timeout_seconds = max(3.0, min(float(timeout_seconds), 30.0))
        self._transport = transport

    def _assert_context(self, context: ConnectionContext) -> None:
        if (
            context.workspace_id != self.context.workspace_id
            or context.connection_id != self.context.connection_id
            or context.provider != self.provider
        ):
            raise ERPNextError(
                "ERPNext adapter context does not match the selected workspace connection."
            )

    async def _assert_public_dns(self) -> None:
        try:
            results = await asyncio.get_running_loop().getaddrinfo(
                self.host, 443, type=socket.SOCK_STREAM
            )
        except OSError:
            raise ERPNextError("ERPNext site hostname could not be resolved.") from None
        addresses = {
            item[4][0].split("%", 1)[0]
            for item in results
            if item and len(item) > 4 and item[4]
        }
        if not addresses:
            raise ERPNextError("ERPNext site hostname returned no addresses.")
        for raw in addresses:
            try:
                address = ipaddress.ip_address(raw)
            except ValueError:
                raise ERPNextError("ERPNext site hostname returned an invalid address.") from None
            if not address.is_global:
                raise ERPNextError(
                    "ERPNext site hostname resolves to a non-public network address and was blocked."
                )

    def _url(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"

    async def _get_json(self, path: str, *, params: Mapping[str, str] | None = None) -> dict[str, Any]:
        await self._assert_public_dns()
        maximum_response_bytes = 5 * 1024 * 1024
        body = bytearray()
        status_code = 0
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds,
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
            ) as client:
                async with client.stream(
                    "GET",
                    self._url(path),
                    params=params,
                    headers={
                        "Accept": "application/json",
                        "Authorization": self._authorization,
                    },
                ) as response:
                    status_code = response.status_code
                    if 300 <= status_code < 400:
                        raise ERPNextError("ERPNext redirects are blocked by the connector security policy.")
                    if response.is_error:
                        raise ERPNextError(f"ERPNext REST API returned HTTP {status_code}.")
                    declared = response.headers.get("Content-Length")
                    if declared:
                        try:
                            declared_size = int(declared)
                        except ValueError:
                            raise ERPNextError("ERPNext returned an invalid Content-Length header.") from None
                        if declared_size < 0 or declared_size > maximum_response_bytes:
                            raise ERPNextError("ERPNext response exceeded the 5 MiB safety limit.")
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > maximum_response_bytes:
                            raise ERPNextError("ERPNext response exceeded the 5 MiB safety limit.")
                        body.extend(chunk)
        except ERPNextError:
            raise
        except httpx.HTTPError as exc:
            raise ERPNextError(
                f"ERPNext REST request failed ({type(exc).__name__})."
            ) from None
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ERPNextError("ERPNext REST API returned invalid JSON.") from None
        if not isinstance(payload, dict):
            raise ERPNextError("ERPNext REST response must be a JSON object.")
        if payload.get("exc") or payload.get("exc_type"):
            raise ERPNextError("ERPNext rejected the API request; check the integration user's DocType permissions.")
        return payload

    async def verify_connection(self, context: ConnectionContext) -> ConnectionCheck:
        self._assert_context(context)
        payload = await self._get_json("api/method/frappe.auth.get_logged_user")
        user = payload.get("message")
        if not isinstance(user, str) or not user.strip():
            raise ERPNextError("ERPNext authentication check returned no logged-in user identity.")
        return ConnectionCheck(
            connected=True,
            message="ERPNext API credentials verified with a read-only identity request.",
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
        spec = DOCTYPE_FIELDS.get(entity_type)
        if spec is None:
            raise ERPNextError("ERPNext reads support only the configured, allowlisted entity types.")
        doctype, fields = spec
        bounded_limit = max(1, min(int(limit), 100))
        offset = 0
        if cursor is not None:
            if not re.fullmatch(r"\d{1,10}", cursor):
                raise ERPNextError("ERPNext pagination cursor must be a decimal offset.")
            offset = int(cursor)
            if offset > 2_000_000_000:
                raise ERPNextError("ERPNext pagination cursor exceeds the supported range.")
        params = {
            "fields": json.dumps(list(fields), separators=(",", ":")),
            "limit_start": str(offset),
            "limit_page_length": str(bounded_limit),
        }
        path = "api/resource/" + quote(doctype, safe="")
        payload = await self._get_json(path, params=params)
        records = payload.get("data")
        if not isinstance(records, list) or any(not isinstance(row, dict) for row in records):
            raise ERPNextError("ERPNext DocType response must contain a data array of objects.")
        has_more = len(records) == bounded_limit
        next_cursor = str(offset + len(records)) if has_more and records else None
        return ConnectorPage(
            records=tuple(records),
            next_cursor=next_cursor,
            has_more=bool(has_more and records),
            metadata={
                "doctype": doctype,
                "limit": bounded_limit,
                "offset": offset,
                "pagination_mode": "limit_start_limit_page_length",
                "read_only": True,
            },
        )

    async def discover_schema(
        self,
        entity_type: str,
        context: ConnectionContext,
    ) -> Mapping[str, Any]:
        page = await self.fetch(entity_type, context, limit=10)
        schema = infer_schema(list(page.records), entity_type=entity_type)
        return {
            **schema,
            "provider": self.provider,
            "doctype": DOCTYPE_FIELDS[entity_type][0],
            "pagination_mode": "limit_start_limit_page_length",
            "has_more_records": page.has_more,
            "sample_values_persisted": False,
        }