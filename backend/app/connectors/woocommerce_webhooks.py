"""Signed, workspace-bound WooCommerce webhook parsing.

The public webhook receiver authenticates a raw delivery using the store's
workspace-owned webhook secret. Only small event metadata is emitted to the
event bus; the worker re-reads the current record through the read-only API.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from collections.abc import Mapping
from urllib.parse import urlsplit

from app.connectors.woocommerce_workspace import validate_woocommerce_base_url
from app.core.connector_contracts import ConnectionContext, ConnectorEventEnvelope


MAX_WOOCOMMERCE_WEBHOOK_BYTES = 1_048_576

TOPIC_ENTITY_TYPES = {
    "product.created": ("product", "product.created"),
    "product.updated": ("product", "product.updated"),
    "order.created": ("sales_order", "sales_order.created"),
    "order.updated": ("sales_order", "sales_order.updated"),
}


class WooCommerceWebhookError(ValueError):
    """Malformed or unsupported WooCommerce webhook delivery."""


class WooCommerceWebhookAuthenticationError(WooCommerceWebhookError):
    """A webhook signature or source identity did not authenticate."""


class WooCommerceWebhookAdapter:
    """Verify and normalize WooCommerce webhooks for exactly one connection."""

    provider = "woocommerce"

    def __init__(self, context: ConnectionContext, credentials: Mapping[str, str]):
        if context.provider != self.provider:
            raise WooCommerceWebhookError("Webhook adapter provider does not match the connection.")
        raw_secret = credentials.get("webhook_secret")
        if not isinstance(raw_secret, str) or not raw_secret.strip():
            raise WooCommerceWebhookError("The WooCommerce connection has no webhook_secret configured.")
        if len(raw_secret) > 4096 or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_secret):
            raise WooCommerceWebhookError("The WooCommerce webhook secret has an invalid format.")
        self.context = context
        self._secret = raw_secret.encode("utf-8")
        self.base_url, self.host = validate_woocommerce_base_url(
            context.configuration.get("base_url")
        )
        account_host = (context.external_account_id or "").strip().lower()
        if account_host != self.host:
            raise WooCommerceWebhookError(
                "WooCommerce webhook connection account does not match its configured store URL."
            )

    def _assert_context(self, context: ConnectionContext) -> None:
        if (
            context.workspace_id != self.context.workspace_id
            or context.connection_id != self.context.connection_id
            or context.provider != self.provider
        ):
            raise WooCommerceWebhookError(
                "WooCommerce webhook context does not match the selected workspace connection."
            )

    def _verify_source(self, source_value: str) -> None:
        try:
            normalized, source_host = validate_woocommerce_base_url(source_value)
        except ValueError:
            raise WooCommerceWebhookAuthenticationError(
                "WooCommerce webhook source does not match the registered store."
            ) from None
        parsed = urlsplit(source_value.strip())
        if (
            source_host != self.host
            or parsed.scheme.lower() != "https"
            or normalized.rstrip("/") != self.base_url.rstrip("/")
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.port not in (None, 443)
        ):
            raise WooCommerceWebhookAuthenticationError(
                "WooCommerce webhook source does not match the registered store."
            )

    async def parse_webhook(
        self,
        headers: Mapping[str, str],
        body: bytes,
        context: ConnectionContext,
    ) -> ConnectorEventEnvelope:
        self._assert_context(context)
        if not isinstance(body, bytes) or not body:
            raise WooCommerceWebhookError("WooCommerce webhook body is empty.")
        if len(body) > MAX_WOOCOMMERCE_WEBHOOK_BYTES:
            raise WooCommerceWebhookError("WooCommerce webhook body exceeds the 1 MiB limit.")

        normalized_headers = {
            str(key).lower(): str(value).strip()
            for key, value in headers.items()
        }
        signature = normalized_headers.get("x-wc-webhook-signature", "")
        delivery_id = normalized_headers.get("x-wc-webhook-delivery-id", "")
        topic = normalized_headers.get("x-wc-webhook-topic", "").lower()
        source = normalized_headers.get("x-wc-webhook-source", "")

        if not signature or not delivery_id or not topic or not source:
            raise WooCommerceWebhookError("Required WooCommerce webhook headers are missing.")
        if len(delivery_id) > 512 or any(ord(ch) < 32 or ord(ch) == 127 for ch in delivery_id):
            raise WooCommerceWebhookError("WooCommerce webhook delivery ID is invalid.")
        if topic not in TOPIC_ENTITY_TYPES:
            raise WooCommerceWebhookError("Unsupported WooCommerce webhook topic.")

        expected_signature = base64.b64encode(
            hmac.new(self._secret, body, hashlib.sha256).digest()
        ).decode("ascii")
        if not hmac.compare_digest(expected_signature, signature):
            raise WooCommerceWebhookAuthenticationError(
                "Invalid WooCommerce webhook signature."
            )
        self._verify_source(source)

        try:
            payload = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise WooCommerceWebhookError("WooCommerce webhook body is not valid JSON.") from None
        if not isinstance(payload, dict):
            raise WooCommerceWebhookError("WooCommerce webhook payload must be a JSON object.")

        record_id = payload.get("id")
        if isinstance(record_id, bool) or not isinstance(record_id, (str, int)):
            raise WooCommerceWebhookError("WooCommerce webhook payload does not contain a valid record ID.")
        external_record_id = str(record_id).strip()
        if (
            not external_record_id
            or len(external_record_id) > 255
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in external_record_id)
            or (isinstance(record_id, int) and record_id <= 0)
        ):
            raise WooCommerceWebhookError("WooCommerce webhook record ID is invalid.")

        entity_type, normalized_event_type = TOPIC_ENTITY_TYPES[topic]
        version = payload.get("date_modified_gmt") or payload.get("date_modified")
        source_version = str(version).strip()[:255] if version else None

        # Do not persist full WooCommerce order/customer/product documents.
        # The planner re-fetches current records through the verified read-only
        # connector, so the event bus needs only stable record metadata.
        metadata_payload = {
            "id": external_record_id,
            "topic": topic,
        }
        return ConnectorEventEnvelope(
            event_id=delivery_id,
            workspace_id=context.workspace_id,
            connection_id=context.connection_id,
            provider=self.provider,
            entity_type=entity_type,
            external_record_id=external_record_id,
            event_type=normalized_event_type,
            payload=metadata_payload,
            source_version=source_version,
            schema_version="woocommerce-webhook-v1",
        )