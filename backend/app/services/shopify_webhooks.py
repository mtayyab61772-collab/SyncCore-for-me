"""Shopify webhook authentication helpers.

Webhook persistence and queueing live in the API event receiver and the
shared event pipeline. This module intentionally has no ORM model dependency.
"""
import base64
import hashlib
import hmac

from app.config import get_settings


settings = get_settings()


def verify_shopify_signature(raw_body: bytes, supplied: str | None) -> bool:
    """Verify Shopify's HMAC-SHA256 signature using constant-time comparison."""
    secret = settings.shopify_client_secret
    if not secret or not supplied:
        return False
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, supplied.strip())
