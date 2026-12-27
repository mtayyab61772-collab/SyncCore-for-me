"""Workspace-isolated, read-only Salesforce REST connector.

Only fixed SOQL statements and Contact/Account sObjects are supported. The
workspace owns an OAuth access token and an instance URL; all query continuation
paths are strictly validated and remain on that configured Salesforce origin.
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

from app.core.connector_contracts import ConnectionCheck, ConnectionContext, ConnectorPage
from app.services.schema_discovery import discover_schema as infer_schema


class SalesforceError(ValueError):
    """Safe Salesforce configuration, policy or API response error."""


SALESFORCE_API_VERSION = "66.0"
SALESFORCE_API_BASE = f"/services/data/v{SALESFORCE_API_VERSION}"
SOBJECT_FIELDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "contact": (
        "Contact",
        (
            "Id", "FirstName", "LastName", "Name", "Email", "Phone",
            "MobilePhone", "Title", "Department", "AccountId", "CreatedDate", "LastModifiedDate",
        ),
    ),
    "company": (
        "Account",
        (
            "Id", "Name", "AccountNumber", "Type", "Industry", "Website",
            "Phone", "BillingStreet", "BillingCity", "BillingState",
            "BillingPostalCode", "BillingCountry", "OwnerId", "CreatedDate", "LastModifiedDate",
        ),
    ),
}
_NEXT_PATH_RE = re.compile(
    r"^/services/data/v66\.0/query/[A-Za-z0-9-]{1,200}$"
)
_HOST_RE = re.compile(
    r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)"
    r"(?:\.(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?))*$"
)


def validate_salesforce_instance_url(value: Any) -> tuple[str, str]:
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise SalesforceError("A Salesforce instance_url is required.")
    parsed = urlsplit(value.strip())
    host = (parsed.hostname or "").lower().rstrip(".")
    try:
        port = parsed.port
    except ValueError:
        raise SalesforceError("Salesforce instance_url contains an invalid port.") from None
    if (
        parsed.scheme.lower() != "https"
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
        or (parsed.hostname or "").endswith(".")
        or not host.endswith(".salesforce.com")
        or not _HOST_RE.fullmatch(host)
    ):
        raise SalesforceError(
            "Salesforce instance_url must be an HTTPS *.salesforce.com hostname with no credentials, query, fragment or non-default port."
        )
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise SalesforceError("Salesforce instance_url must use a DNS hostname, not an IP address.")
    path = parsed.path.rstrip("/")
    if path:
        raise SalesforceError(
            "Salesforce instance_url must identify the instance origin only; API paths are added by the connector."
        )
    return f"https://{host}", host


class SalesforceWorkspaceAdapter:
    """Read-only Salesforce REST adapter bound to one workspace connection."""

    provider = "salesforce"

    def __init__(
        self,
        context: ConnectionContext,
        credentials: Mapping[str, str],
        *,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.context = context
        self.instance_url, self.host = validate_salesforce_instance_url(
            context.configuration.get("instance_url")
        )
        if context.external_account_id.strip().lower() != self.host:
            raise SalesforceError(
                "Salesforce external_account_id must match the instance_url hostname."
            )
        token = credentials.get("access_token", "")
        if not isinstance(token, str) or not token.strip():
            raise SalesforceError("The Salesforce connection is missing its access_token credential.")
        token = token.strip()
        if (
            len(token) > 8192
            or any(ord(ch) < 33 or ord(ch) == 127 for ch in token)
            or any(ch in token for ch in "\r\n")
        ):
            raise SalesforceError("Salesforce access_token contains invalid characters.")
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
            raise SalesforceError(
                "Salesforce adapter context does not match the selected workspace connection."
            )

    async def _assert_public_dns(self) -> None:
        try:
            results = await asyncio.get_running_loop().getaddrinfo(
                self.host, 443, type=socket.SOCK_STREAM
            )
        except OSError:
            raise SalesforceError("Salesforce instance hostname could not be resolved.") from None
        addresses = {
            item[4][0].split("%", 1)[0]
            for item in results
            if item and len(item) > 4 and item[4]
        }
        if not addresses:
            raise SalesforceError("Salesforce instance hostname returned no addresses.")
        for raw in addresses:
            try:
                address = ipaddress.ip_address(raw)
            except ValueError:
                raise SalesforceError("Salesforce instance hostname returned an invalid address.") from None
            if not address.is_global:
                raise SalesforceError(
                    "Salesforce instance hostname resolved to a non-public network address and was blocked."
                )

    async def _get_json(
        self,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        if path.startswith("/"):
            request_path = path
        else:
            request_path = "/" + path
        parsed_path = urlsplit(request_path)
        if parsed_path.scheme or parsed_path.netloc or not request_path.startswith("/services/data/v66.0/"):
            raise SalesforceError("Salesforce request path is outside the fixed REST API allowlist.")
        if "\\" in request_path or "%" in request_path or any(
            part in {".", ".."} for part in request_path.split("/")
        ):
            raise SalesforceError("Salesforce request path contains an invalid segment.")
        await self._assert_public_dns()
        body = bytearray()
        max_bytes = 5 * 1024 * 1024
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds,
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
            ) as client:
                async with client.stream(
                    "GET",
                    self.instance_url + request_path,
                    params=params,
                    headers={
                        "Accept": "application/json",
                        "Authorization": self._authorization,
                    },
                ) as response:
                    if 300 <= response.status_code < 400:
                        raise SalesforceError("Salesforce redirects are blocked by the connector security policy.")
                    if response.is_error:
                        raise SalesforceError(f"Salesforce REST API returned HTTP {response.status_code}.")
                    content_length = response.headers.get("Content-Length")
                    if content_length:
                        try:
                            declared = int(content_length)
                        except ValueError:
                            raise SalesforceError("Salesforce returned an invalid Content-Length header.") from None
                        if declared < 0 or declared > max_bytes:
                            raise SalesforceError("Salesforce response exceeded the 5 MiB safety limit.")
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > max_bytes:
                            raise SalesforceError("Salesforce response exceeded the 5 MiB safety limit.")
                        body.extend(chunk)
        except SalesforceError:
            raise
        except httpx.HTTPError as exc:
            raise SalesforceError(
                f"Salesforce REST request failed ({type(exc).__name__})."
            ) from None
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise SalesforceError("Salesforce REST API returned invalid JSON.") from None
        if not isinstance(payload, dict):
            raise SalesforceError("Salesforce REST response must be a JSON object.")
        if isinstance(payload.get("errorCode"), str):
            raise SalesforceError("Salesforce rejected the API request; check access token and object permissions.")
        return payload

    async def verify_connection(self, context: ConnectionContext) -> ConnectionCheck:
        self._assert_context(context)
        payload = await self._get_json(f"{SALESFORCE_API_BASE}/")
        if not isinstance(payload.get("sobjects"), str) or not isinstance(payload.get("query"), str):
            raise SalesforceError("Salesforce REST version root returned an invalid resource map.")
        return ConnectionCheck(
            connected=True,
            message="Salesforce bearer token and instance URL verified with a read-only REST request.",
            account_name=self.host,
            account_id=self.host,
            granted_scopes=(),
        )

    async def _query(
        self,
        entity_type: str,
        *,
        next_path: str | None = None,
        limit: int = 100,
    ) -> tuple[list[dict[str, Any]], str | None, int | None]:
        spec = SOBJECT_FIELDS.get(entity_type)
        if spec is None:
            raise SalesforceError("Salesforce reads support Contact and Account entities only.")
        sobject, fields = spec
        bounded_limit = max(1, min(int(limit), 100))
        if next_path is None:
            selected = ",".join(fields)
            soql = f"SELECT {selected} FROM {sobject} ORDER BY Id LIMIT {bounded_limit}"
            payload = await self._get_json(
                f"{SALESFORCE_API_BASE}/query",
                params={"q": soql},
            )
        else:
            if not isinstance(next_path, str) or not _NEXT_PATH_RE.fullmatch(next_path):
                raise SalesforceError("Salesforce nextRecordsUrl cursor is invalid.")
            payload = await self._get_json(next_path)
        records = payload.get("records")
        if not isinstance(records, list) or any(not isinstance(row, dict) for row in records):
            raise SalesforceError("Salesforce query response must contain a records array of objects.")
        done = payload.get("done")
        if not isinstance(done, bool):
            raise SalesforceError("Salesforce query response is missing its done flag.")
        next_url = payload.get("nextRecordsUrl")
        if done:
            if next_url not in (None, ""):
                raise SalesforceError("Salesforce returned a continuation URL after marking the query done.")
            next_cursor = None
        else:
            if not isinstance(next_url, str) or not _NEXT_PATH_RE.fullmatch(next_url):
                raise SalesforceError("Salesforce query response returned an invalid nextRecordsUrl.")
            next_cursor = next_url
        total_size = payload.get("totalSize")
        if total_size is not None and (not isinstance(total_size, int) or total_size < 0):
            raise SalesforceError("Salesforce returned an invalid totalSize.")
        return records, next_cursor, total_size

    async def fetch(
        self,
        entity_type: str,
        context: ConnectionContext,
        *,
        cursor: str | None = None,
        limit: int = 100,
    ) -> ConnectorPage:
        self._assert_context(context)
        records, next_cursor, total_size = await self._query(
            entity_type,
            next_path=cursor,
            limit=max(1, min(int(limit), 100)),
        )
        return ConnectorPage(
            records=tuple(records),
            next_cursor=next_cursor,
            has_more=next_cursor is not None,
            metadata={
                "sobject": SOBJECT_FIELDS[entity_type][0],
                "limit": max(1, min(int(limit), 100)),
                "total_size": total_size,
                "pagination_mode": "nextRecordsUrl",
                "read_only": True,
            },
        )

    async def discover_schema(
        self,
        entity_type: str,
        context: ConnectionContext,
    ) -> Mapping[str, Any]:
        self._assert_context(context)
        sobject_spec = SOBJECT_FIELDS.get(entity_type)
        if sobject_spec is None:
            raise SalesforceError("Salesforce schema discovery supports Contact and Account only.")
        sobject, allowed_fields = sobject_spec
        description = await self._get_json(
            f"{SALESFORCE_API_BASE}/sobjects/{sobject}/describe"
        )
        raw_fields = description.get("fields")
        if not isinstance(raw_fields, list):
            raise SalesforceError("Salesforce describe response did not contain field metadata.")
        field_by_name = {
            item.get("name"): item
            for item in raw_fields
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        }
        selected: list[dict[str, Any]] = []
        for field_name in allowed_fields:
            item = field_by_name.get(field_name)
            if not item:
                continue
            selected.append({
                "path": field_name,
                "type": str(item.get("type") or "unknown"),
                "label": str(item.get("label") or field_name),
                "required": not bool(item.get("nillable", True)),
                "source_metadata_only": True,
            })
        if not selected:
            raise SalesforceError("Salesforce describe returned no fields from the allowed field set.")
        canonical_version = "salesforce-rest-66.0"
        schema_json = json.dumps(
            {"entity_type": entity_type, "sobject": sobject, "fields": selected},
            sort_keys=True,
            separators=(",", ":"),
        )
        import hashlib
        return {
            "schema_format": "synccore-salesforce-describe-v1",
            "schema_version": canonical_version,
            "schema_hash": hashlib.sha256(schema_json.encode("utf-8")).hexdigest(),
            "field_count": len(selected),
            "sample_count": 0,
            "fields": selected,
            "provider": self.provider,
            "sobject": sobject,
            "sample_values_persisted": False,
        }