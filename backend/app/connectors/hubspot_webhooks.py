"""HubSpot signature-v3 webhook validation and event normalization."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from app.connectors.hubspot_workspace import validate_hubspot_portal_id
from app.core.connector_contracts import ConnectionContext, ConnectorEventEnvelope


MAX_HUBSPOT_WEBHOOK_BYTES = 1_048_576
MAX_HUBSPOT_WEBHOOK_EVENTS = 100
HUBSPOT_SIGNATURE_MAX_AGE_MS = 300_000

_URI_DECODE_MAP = {
    "%3A": ":", "%2F": "/", "%3F": "?", "%40": "@",
    "%21": "!", "%24": "$", "%27": "'", "%28": "(",
    "%29": ")", "%2A": "*", "%2C": ",", "%3B": ";",
}

_SUBSCRIPTIONS = {
    "contact.creation": ("contact", "contact.created"),
    "contact.propertyChange": ("contact", "contact.updated"),
    "company.creation": ("company", "company.created"),
    "company.propertyChange": ("company", "company.updated"),
}


class HubSpotWebhookError(ValueError):
    """Malformed, unsupported or unauthenticated HubSpot webhook delivery."""


class HubSpotWebhookAuthenticationError(HubSpotWebhookError):
    """A HubSpot signature or timestamp did not authenticate."""


class HubSpotWebhookAdapter:
    """Validate HubSpot's v3 HMAC and normalize bounded CRM event batches."""

    provider = "hubspot"

    def __init__(
        self,
        context: ConnectionContext,
        credentials: Mapping[str, str],
        *,
        request_uri: str,
        request_method: str = "POST",
    ):
        if context.provider != self.provider:
            raise HubSpotWebhookError("Webhook adapter provider does not match the connection.")
        self.portal_id = validate_hubspot_portal_id(context.external_account_id)
        secret = credentials.get("webhook_secret", "")
        if not isinstance(secret, str) or not secret.strip():
            raise HubSpotWebhookError("The HubSpot connection has no webhook_secret configured.")
        if len(secret) > 4096 or any(ord(ch) < 32 or ord(ch) == 127 for ch in secret):
            raise HubSpotWebhookError("The HubSpot webhook secret has an invalid format.")
        parsed = urlsplit(request_uri)
        if (
            parsed.scheme.lower() != "https"
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
        ):
            raise HubSpotWebhookError("The HubSpot request URI must be an absolute HTTPS URL.")
        if request_method.upper() != "POST":
            raise HubSpotWebhookError("HubSpot webhook receiver accepts POST requests only.")
        self.context = context
        self._secret = secret.encode("utf-8")
        self.request_uri = request_uri
        self.request_method = request_method.upper()

    def _assert_context(self, context: ConnectionContext) -> None:
        if (
            context.workspace_id != self.context.workspace_id
            or context.connection_id != self.context.connection_id
            or context.provider != self.provider
            or context.external_account_id != self.context.external_account_id
        ):
            raise HubSpotWebhookError(
                "HubSpot webhook context does not match the selected workspace connection."
            )

    @staticmethod
    def _request_uri_for_signature(uri: str) -> str:
        result = uri
        for encoded, decoded in _URI_DECODE_MAP.items():
            result = re.sub(encoded, lambda _match, value=decoded: value, result, flags=re.IGNORECASE)
        return result

    def _verify_signature(self, headers: Mapping[str, str], body: bytes) -> None:
        values = {str(key).lower(): str(value).strip() for key, value in headers.items()}
        signature = values.get("x-hubspot-signature-v3", "")
        timestamp = values.get("x-hubspot-request-timestamp", "")
        if not signature or not timestamp or not re.fullmatch(r"[0-9]{10,16}", timestamp):
            raise HubSpotWebhookAuthenticationError("HubSpot v3 signature headers are missing or malformed.")
        try:
            timestamp_ms = int(timestamp)
        except ValueError:
            raise HubSpotWebhookAuthenticationError("HubSpot request timestamp is invalid.") from None
        if abs(int(time.time() * 1000) - timestamp_ms) > HUBSPOT_SIGNATURE_MAX_AGE_MS:
            raise HubSpotWebhookAuthenticationError("HubSpot webhook request timestamp is outside the five-minute window.")
        try:
            body_text = body.decode("utf-8")
        except UnicodeDecodeError:
            raise HubSpotWebhookError("HubSpot webhook body must be UTF-8 JSON.") from None
        source = (
            self.request_method
            + self._request_uri_for_signature(self.request_uri)
            + body_text
            + timestamp
        ).encode("utf-8")
        expected = base64.b64encode(
            hmac.new(self._secret, source, hashlib.sha256).digest()
        ).decode("ascii")
        if not hmac.compare_digest(expected, signature):
            raise HubSpotWebhookAuthenticationError("Invalid HubSpot v3 webhook signature.")

    @staticmethod
    def _positive_id(value: Any, field_name: str) -> str:
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            raise HubSpotWebhookError(f"HubSpot webhook {field_name} is invalid.")
        result = str(value).strip()
        if not re.fullmatch(r"[0-9]{1,30}", result) or int(result) <= 0:
            raise HubSpotWebhookError(f"HubSpot webhook {field_name} is invalid.")
        return result

    async def parse_webhook_batch(
        self,
        headers: Mapping[str, str],
        body: bytes,
        context: ConnectionContext,
    ) -> tuple[ConnectorEventEnvelope, ...]:
        self._assert_context(context)
        if not isinstance(body, bytes) or not body:
            raise HubSpotWebhookError("HubSpot webhook body is empty.")
        if len(body) > MAX_HUBSPOT_WEBHOOK_BYTES:
            raise HubSpotWebhookError("HubSpot webhook body exceeds the 1 MiB limit.")
        self._verify_signature(headers, body)

        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise HubSpotWebhookError("HubSpot webhook body is not valid UTF-8 JSON.") from None
        if (
            not isinstance(decoded, list)
            or not decoded
            or len(decoded) > MAX_HUBSPOT_WEBHOOK_EVENTS
            or any(not isinstance(item, dict) for item in decoded)
        ):
            raise HubSpotWebhookError("HubSpot webhook body must be a non-empty array of at most 100 event objects.")

        envelopes: list[ConnectorEventEnvelope] = []
        batch_event_ids: set[str] = set()
        for item in decoded:
            portal_id = self._positive_id(item.get("portalId"), "portalId")
            if portal_id != self.portal_id:
                raise HubSpotWebhookAuthenticationError(
                    "HubSpot event portal does not match the registered workspace connection."
                )
            subscription = item.get("subscriptionType")
            subscription_spec = _SUBSCRIPTIONS.get(subscription) if isinstance(subscription, str) else None
            if subscription_spec is None:
                raise HubSpotWebhookError("HubSpot webhook subscription type is not enabled.")
            entity_type, event_type = subscription_spec
            event_id = self._positive_id(item.get("eventId"), "eventId")
            if event_id in batch_event_ids:
                raise HubSpotWebhookError("HubSpot webhook batch contains a duplicate event ID.")
            batch_event_ids.add(event_id)
            object_id = self._positive_id(item.get("objectId"), "objectId")
            occurred_at_raw = item.get("occurredAt")
            occurred_at = None
            source_version = None
            if occurred_at_raw is not None:
                occurred_at_text = self._positive_id(occurred_at_raw, "occurredAt")
                occurred_at_ms = int(occurred_at_text)
                # Reject implausibly large timestamps rather than allowing
                # datetime conversion overflow; preserve the raw millis too.
                if occurred_at_ms > 9_999_999_999_999:
                    raise HubSpotWebhookError("HubSpot event occurredAt timestamp is invalid.")
                occurred_at = datetime.fromtimestamp(
                    occurred_at_ms / 1000,
                    tz=timezone.utc,
                )
                source_version = occurred_at_text

            envelopes.append(ConnectorEventEnvelope(
                event_id=event_id,
                workspace_id=context.workspace_id,
                connection_id=context.connection_id,
                provider=self.provider,
                entity_type=entity_type,
                external_record_id=object_id,
                event_type=event_type,
                payload={
                    "object_id": object_id,
                    "subscription_type": subscription,
                },
                source_version=source_version,
                schema_version="hubspot-webhook-v3",
                occurred_at=occurred_at,
            ))
        return tuple(envelopes)

    async def parse_webhook(
        self,
        headers: Mapping[str, str],
        body: bytes,
        context: ConnectionContext,
    ) -> ConnectorEventEnvelope:
        """Single-event form of WebhookIngestionConnector's base contract."""
        envelopes = await self.parse_webhook_batch(headers, body, context)
        if len(envelopes) != 1:
            raise HubSpotWebhookError(
                "HubSpot sends batched webhooks; use parse_webhook_batch for this provider."
            )
        return envelopes[0]