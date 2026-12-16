[Reading 28 lines from start (total: 28 lines, 0 remaining)]

import pytest

from app.config import Settings


def test_shopify_domain_normalizes_url():
    settings = Settings(_env_file=None, shopify_shop_domain="https://sample-store.myshopify.com/admin")
    assert settings.shopify_shop_domain == "sample-store.myshopify.com"


def test_shopify_domain_rejects_non_shopify_host():
    with pytest.raises(ValueError):
        Settings(_env_file=None, shopify_shop_domain="https://example.com")


def test_connectors_are_unconfigured_without_credentials(monkeypatch):
    for key in (
        "SHOPIFY_SHOP_DOMAIN", "SHOPIFY_CLIENT_ID", "SHOPIFY_CLIENT_SECRET",
        "SAP_API_KEY", "ZOHO_CLIENT_ID", "ZOHO_CLIENT_SECRET",
        "ZOHO_REFRESH_TOKEN", "ZOHO_ORGANIZATION_ID",
    ):
        monkeypatch.delenv(key, raising=False)
    settings = Settings(_env_file=None)
    assert settings.shopify_is_configured is False
    assert settings.sap_is_configured is False
    assert settings.zoho_is_configured is False
    assert settings.sync_write_enabled is False
    assert settings.sap_write_enabled is False
