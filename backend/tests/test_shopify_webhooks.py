[Reading 27 lines from start (total: 27 lines, 0 remaining)]

import base64
import hashlib
import hmac

from app.services import shopify_webhooks


def test_shopify_webhook_signature_accepts_valid_hmac(monkeypatch):
    secret = "local-test-secret"
    body = b'{"id":123,"title":"Webhook test"}'
    digest = hmac.new(secret.encode(), body, hashlib.sha256).digest()
    signature = base64.b64encode(digest).decode()
    monkeypatch.setattr(shopify_webhooks.settings, "shopify_client_secret", secret)

    assert shopify_webhooks.verify_shopify_signature(body, signature) is True


def test_shopify_webhook_signature_rejects_invalid_hmac(monkeypatch):
    monkeypatch.setattr(shopify_webhooks.settings, "shopify_client_secret", "local-test-secret")

    assert shopify_webhooks.verify_shopify_signature(b'{"id":123}', "invalid") is False


def test_shopify_webhook_signature_fails_closed_without_secret(monkeypatch):
    monkeypatch.setattr(shopify_webhooks.settings, "shopify_client_secret", None)

    assert shopify_webhooks.verify_shopify_signature(b'{"id":123}', "anything") is False
