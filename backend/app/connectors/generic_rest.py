"""Secure, read-only generic REST adapter for customer-approved API hosts.

This is a deliberately bounded integration surface, not an arbitrary URL fetcher.
The API host must be allowlisted by an operator in SyncCore's environment. A
workspace may then define entity endpoint paths under that approved HTTPS host.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
import time
from typing import Any, Mapping
from urllib.parse import urlsplit

import httpx

from app.core.connector_contracts import (
    ConnectionCheck,
    ConnectionContext,
    ConnectorPage,
)
from app.services.schema_discovery import discover_schema


class GenericRestError(ValueError):
    """Safe configuration, network-policy or provider error."""


_ENTITY_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_HEADER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}$")
_RESPONSE_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_FORBIDDEN_HEADER_NAMES = {
    "authorization", "proxy-authorization", "host", "cookie", "set-cookie",
    "content-length", "transfer-encoding", "connection", "upgrade",
}


def allowed_generic_rest_hosts(value: str | None) -> frozenset[str]:
    hosts = set()
    for item in (value or "").split(","):
        host = item.strip().lower().rstrip(".")
        if not host:
            continue
        if not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)(?:\.(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?))*", host):
            raise GenericRestError("Generic REST host allowlist contains an invalid hostname.")
        hosts.add(host)
    return frozenset(hosts)


def validate_generic_rest_configuration(
    configuration: Mapping[str, Any],
    allowed_hosts_csv: str | None,
) -> tuple[str, dict[str, str], str]:
    """Validate the non-secret, per-connection generic REST configuration."""
    if not isinstance(configuration, Mapping):
        raise GenericRestError("Generic REST configuration must be a JSON object.")
    allowlist = allowed_generic_rest_hosts(allowed_hosts_csv)
    if not allowlist:
        raise GenericRestError(
            "Generic REST is disabled until an operator configures SYNCCORE_GENERIC_REST_ALLOWED_HOSTS."
        )

    base_url = configuration.get("base_url")
    if not isinstance(base_url, str) or len(base_url) > 512:
        raise GenericRestError("A valid HTTPS API base_url is required.")
    parsed = urlsplit(base_url)
    host = (parsed.hostname or "").lower().rstrip(".")
    try:
        port = parsed.port
    except ValueError:
        raise GenericRestError("Generic REST base_url contains an invalid port.") from None
    if (
        parsed.scheme != "https"
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
        or (parsed.hostname or "").endswith(".")
    ):
        raise GenericRestError(
            "Generic REST base_url must be HTTPS, use the default port, and contain no credentials, query, fragment or traversal path."
        )
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise GenericRestError("Generic REST base_url must use an allowlisted DNS hostname, not an IP address.")
    if host not in allowlist:
        raise GenericRestError("Generic REST API host is not in the operator allowlist.")

    endpoints = configuration.get("entities")
    if not isinstance(endpoints, dict) or not 1 <= len(endpoints) <= 25:
        raise GenericRestError("Configure between 1 and 25 entity endpoint paths.")
    normalized: dict[str, str] = {}
    for entity, route in endpoints.items():
        if not isinstance(entity, str) or not _ENTITY_KEY.fullmatch(entity):
            raise GenericRestError("Entity names must be lowercase connector keys.")
        if not isinstance(route, str) or len(route) > 512 or not route.startswith("/"):
            raise GenericRestError("Each entity endpoint must be a relative absolute-path beginning with '/'.")
        route_parts = urlsplit(route)
        if (
            route_parts.scheme or route_parts.netloc or route_parts.query
            or route_parts.fragment or "?" in route or "#" in route
            or "\\" in route or "%" in route
            or any(part in {".", ".."} for part in route.split("/"))
            or "//" in route
            or any(ord(ch) < 32 for ch in route)
        ):
            raise GenericRestError("Entity endpoint paths cannot contain a host, query, fragment or traversal segment.")
        normalized[entity] = route

    response_key = configuration.get("response_key", "data")
    if not isinstance(response_key, str) or not _RESPONSE_KEY.fullmatch(response_key):
        raise GenericRestError("response_key must be a simple JSON object field name.")
    auth_type = configuration.get("auth_type", "bearer")
    if not isinstance(auth_type, str) or auth_type not in {"bearer", "api_key_header", "basic", "oauth2_client_credentials"}:
        raise GenericRestError("Generic REST authentication must be bearer, api_key_header, basic or oauth2_client_credentials.")
    if auth_type == "oauth2_client_credentials":
        token_path = configuration.get("oauth_token_path", "/oauth/token")
        if not isinstance(token_path, str) or len(token_path) > 512 or not token_path.startswith("/"):
            raise GenericRestError("OAuth2 token endpoint must be a relative path on the approved API host.")
        parts = urlsplit(token_path)
        if (parts.scheme or parts.netloc or parts.query or parts.fragment or "\\" in token_path
            or "%" in token_path or "//" in token_path
            or any(part in {".", ".."} for part in token_path.split("/"))
            or any(ord(ch) < 32 for ch in token_path)):
            raise GenericRestError("OAuth2 token endpoint path contains an unsafe component.")
        scopes = configuration.get("oauth_scopes", "")
        if not isinstance(scopes, str) or len(scopes) > 1000 or any(ord(ch) < 32 for ch in scopes):
            raise GenericRestError("OAuth2 scopes must be a plain string of at most 1000 characters.")
    auth_header = configuration.get("auth_header", "X-API-Key")
    if auth_type == "api_key_header" and (
        not isinstance(auth_header, str)
        or not _HEADER_NAME.fullmatch(auth_header)
        or auth_header.lower() in _FORBIDDEN_HEADER_NAMES
    ):
        raise GenericRestError("Generic REST API key header name is not permitted.")
    return base_url.rstrip("/"), normalized, response_key


class GenericRestWorkspaceAdapter:
    provider = "generic_rest"

    def __init__(
        self,
        context: ConnectionContext,
        credentials: Mapping[str, str],
        *,
        allowed_hosts_csv: str | None,
        timeout_seconds: float = 15.0,
    ):
        self.context = context
        self.credentials = dict(credentials)
        self.timeout_seconds = max(3.0, min(float(timeout_seconds), 30.0))
        self.base_url, self.endpoints, self.response_key = validate_generic_rest_configuration(
            context.configuration, allowed_hosts_csv
        )
        self.host = (urlsplit(self.base_url).hostname or "").lower()
        self.auth_type = str(context.configuration.get("auth_type") or "bearer").lower()
        self.oauth_token_path = str(context.configuration.get("oauth_token_path") or "/oauth/token")
        self.oauth_scopes = str(context.configuration.get("oauth_scopes") or "")
        self._oauth_token: str | None = None
        self._oauth_token_expires_at = 0.0
        self._oauth_lock = asyncio.Lock()
        self.auth_header = str(context.configuration.get("auth_header") or "X-API-Key")
        if self.auth_type not in {"bearer", "api_key_header", "basic", "oauth2_client_credentials"}:
            raise GenericRestError("Generic REST authentication profile is not supported.")
        if self.auth_type == "api_key_header":
            if (
                not _HEADER_NAME.fullmatch(self.auth_header)
                or self.auth_header.lower() in _FORBIDDEN_HEADER_NAMES
            ):
                raise GenericRestError("Generic REST API key header name is not permitted.")
        self._headers = self._build_headers()

    def _build_headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.auth_type == "oauth2_client_credentials":
            if not self.credentials.get("client_id", "").strip() or not self.credentials.get("client_secret", ""):
                raise GenericRestError("OAuth2 client credentials are missing client_id or client_secret.")
        elif self.auth_type == "bearer":
            token = self.credentials.get("token", "")
            if not token.strip():
                raise GenericRestError("The generic REST connection is missing its bearer token.")
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in token):
                raise GenericRestError("The bearer token contains invalid characters.")
            headers["Authorization"] = "Bearer " + token.strip()
        elif self.auth_type == "api_key_header":
            api_key = self.credentials.get("api_key", "")
            if not api_key.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in api_key):
                raise GenericRestError("The generic REST connection is missing a valid API key.")
            headers[self.auth_header] = api_key.strip()
        elif self.auth_type == "basic":
            username = self.credentials.get("username", "")
            password = self.credentials.get("password", "")
            if not username.strip() or not password:
                raise GenericRestError("The generic REST connection requires a username and password.")
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in username + password):
                raise GenericRestError("Basic authentication values contain invalid characters.")
            # Basic credentials are applied by httpx without being stored in headers.
        return headers

    def _assert_context(self, context: ConnectionContext) -> None:
        if (
            context.workspace_id != self.context.workspace_id
            or context.connection_id != self.context.connection_id
            or context.provider != self.provider
        ):
            raise GenericRestError(
                "Generic REST adapter context does not match the selected workspace connection."
            )

    async def _assert_public_dns(self) -> None:
        """Fail closed if an allowlisted host resolves to a non-public address."""
        try:
            results = await asyncio.get_running_loop().getaddrinfo(
                self.host, 443, type=socket.SOCK_STREAM
            )
        except OSError:
            raise GenericRestError("Generic REST API hostname could not be resolved.") from None
        addresses = {
            item[4][0].split("%", 1)[0]
            for item in results
            if item and len(item) > 4 and item[4]
        }
        if not addresses:
            raise GenericRestError("Generic REST API hostname returned no addresses.")
        for value in addresses:
            try:
                address = ipaddress.ip_address(value)
            except ValueError:
                raise GenericRestError("Generic REST API hostname returned an invalid address.") from None
            if not address.is_global:
                raise GenericRestError(
                    "Generic REST API hostname resolves to a non-public network address and was blocked."
                )

    def _url(self, path: str) -> str:
        if path not in self.endpoints.values():
            raise GenericRestError("The requested entity endpoint is not registered.")
        return self.base_url + path

    async def _oauth2_access_token(self) -> str:
        """Acquire/cache a client-credentials token; secrets remain workspace-scoped."""
        now = time.monotonic()
        if self._oauth_token and now < self._oauth_token_expires_at:
            return self._oauth_token
        async with self._oauth_lock:
            now = time.monotonic()
            if self._oauth_token and now < self._oauth_token_expires_at:
                return self._oauth_token
            form = {
                "grant_type": "client_credentials",
                "client_id": self.credentials["client_id"],
                "client_secret": self.credentials["client_secret"],
            }
            if self.oauth_scopes:
                form["scope"] = self.oauth_scopes
            body = bytearray()
            try:
                async with httpx.AsyncClient(
                    timeout=self.timeout_seconds,
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    async with client.stream(
                        "POST", self.base_url + self.oauth_token_path,
                        data=form, headers={"Accept": "application/json"},
                    ) as response:
                        if 300 <= response.status_code < 400:
                            raise GenericRestError("OAuth2 token endpoint redirects are blocked.")
                        if response.is_error:
                            raise GenericRestError(f"OAuth2 token endpoint returned HTTP {response.status_code}.")
                        declared = response.headers.get("content-length")
                        if declared:
                            try:
                                declared_length = int(declared)
                                if declared_length < 0 or declared_length > 65536:
                                    raise GenericRestError("OAuth2 token response exceeded the 64 KiB safety limit.")
                            except ValueError:
                                raise GenericRestError("OAuth2 token endpoint returned invalid Content-Length.") from None
                        async for chunk in response.aiter_bytes():
                            if len(body) + len(chunk) > 65536:
                                raise GenericRestError("OAuth2 token response exceeded the 64 KiB safety limit.")
                            body.extend(chunk)
            except GenericRestError:
                raise
            except httpx.HTTPError as exc:
                raise GenericRestError(f"OAuth2 token request failed ({type(exc).__name__}).") from None
            try:
                payload = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise GenericRestError("OAuth2 token endpoint returned invalid JSON.") from None
            token = payload.get("access_token") if isinstance(payload, dict) else None
            token_type = payload.get("token_type", "Bearer") if isinstance(payload, dict) else None
            if (not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token.strip())
                or not isinstance(token_type, str) or token_type.lower() != "bearer"):
                raise GenericRestError("OAuth2 token response did not contain a valid Bearer access_token.")
            expires_in = payload.get("expires_in", 3600)
            if isinstance(expires_in, bool) or not isinstance(expires_in, (int, float)) or expires_in <= 0:
                raise GenericRestError("OAuth2 token response contained an invalid expires_in value.")
            self._oauth_token = token.strip()
            self._oauth_token_expires_at = time.monotonic() + max(1.0, min(float(expires_in) - 30.0, 86400.0))
            return self._oauth_token

    async def _get_json(
        self,
        path: str,
        *,
        limit: int,
        offset: int,
    ) -> Any:
        await self._assert_public_dns()
        auth = None
        request_headers = dict(self._headers)
        if self.auth_type == "oauth2_client_credentials":
            request_headers["Authorization"] = "Bearer " + await self._oauth2_access_token()
        if self.auth_type == "basic":
            auth = httpx.BasicAuth(
                self.credentials["username"],
                self.credentials["password"],
            )
        maximum_response_bytes = 5 * 1024 * 1024
        body = bytearray()
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                async with client.stream(
                    "GET",
                    self._url(path),
                    params={"limit": limit, "offset": offset},
                    headers=request_headers,
                    auth=auth,
                ) as response:
                    if 300 <= response.status_code < 400:
                        raise GenericRestError("Generic REST redirects are blocked by the connector security policy.")
                    if response.is_error:
                        raise GenericRestError(f"Generic REST provider returned HTTP {response.status_code}.")
                    content_length = response.headers.get("content-length")
                    if content_length:
                        try:
                            declared_length = int(content_length)
                        except ValueError:
                            raise GenericRestError("Generic REST provider returned an invalid Content-Length header.") from None
                        if declared_length < 0 or declared_length > maximum_response_bytes:
                            raise GenericRestError("Generic REST response exceeded the 5 MiB safety limit.")
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > maximum_response_bytes:
                            raise GenericRestError("Generic REST response exceeded the 5 MiB safety limit.")
                        body.extend(chunk)
        except GenericRestError:
            raise
        except httpx.HTTPError as exc:
            raise GenericRestError(
                f"Generic REST request failed ({type(exc).__name__})."
            ) from None
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise GenericRestError("Generic REST provider returned invalid UTF-8 JSON.") from None

    def _records_from_payload(self, payload: Any) -> tuple[list[dict[str, Any]], bool | None]:
        has_more: bool | None = None
        if isinstance(payload, list):
            records = payload
        elif isinstance(payload, dict):
            records = payload.get(self.response_key)
            if "has_more" in payload and isinstance(payload["has_more"], bool):
                has_more = payload["has_more"]
        else:
            records = None
        if not isinstance(records, list) or any(not isinstance(item, dict) for item in records):
            raise GenericRestError(
                f"Generic REST response must be a JSON array or an object containing '{self.response_key}' as an array of objects."
            )
        return records, has_more

    async def verify_connection(self, context: ConnectionContext) -> ConnectionCheck:
        self._assert_context(context)
        if not self.endpoints:
            raise GenericRestError("At least one entity endpoint must be configured.")
        entity, path = next(iter(self.endpoints.items()))
        payload = await self._get_json(path, limit=1, offset=0)
        self._records_from_payload(payload)
        return ConnectionCheck(
            connected=True,
            account_name=self.host,
            account_id=self.host,
            message=f"Generic REST API verified using a bounded read-only request for '{entity}'.",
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
        if entity_type not in self.endpoints:
            raise GenericRestError("The requested entity is not configured for this REST connection.")
        bounded_limit = max(1, min(int(limit), 100))
        if cursor is None:
            offset = 0
        else:
            if not re.fullmatch(r"\d{1,10}", cursor):
                raise GenericRestError("Generic REST pagination cursor must be a decimal offset.")
            offset = int(cursor)
        if offset > 2_000_000_000:
            raise GenericRestError("Generic REST pagination cursor exceeds the supported range.")
        payload = await self._get_json(
            self.endpoints[entity_type],
            limit=bounded_limit,
            offset=offset,
        )
        records, provider_has_more = self._records_from_payload(payload)
        has_more = provider_has_more if provider_has_more is not None else len(records) == bounded_limit
        next_cursor = str(offset + len(records)) if has_more and records else None
        return ConnectorPage(
            records=tuple(records),
            next_cursor=next_cursor,
            has_more=bool(has_more and records),
            metadata={
                "limit": bounded_limit,
                "offset": offset,
                "pagination_mode": "limit_offset",
                "response_key": self.response_key,
            },
        )

    async def discover_schema(
        self,
        entity_type: str,
        context: ConnectionContext,
    ) -> Mapping[str, Any]:
        page = await self.fetch(entity_type, context, limit=10)
        schema = discover_schema(
            list(page.records),
            entity_type=entity_type,
        )
        return {
            **schema,
            "provider": self.provider,
            "pagination_mode": "limit_offset",
            "has_more_records": page.has_more,
            "sample_values_persisted": False,
        }