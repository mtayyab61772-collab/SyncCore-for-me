[Reading 22 lines from start (total: 22 lines, 0 remaining)]

"""Opt-in live test. Run only after the app is installed and scopes are approved."""
import os

import pytest

from app.config import Settings
from app.connectors.shopify import ShopifyConnector


@pytest.mark.asyncio
async def test_live_shopify_connection():
    if os.getenv("RUN_LIVE_SHOPIFY_TESTS") != "1":
        pytest.skip("Set RUN_LIVE_SHOPIFY_TESTS=1 to run the live Shopify test.")

    settings = Settings()
    if not settings.shopify_is_configured:
        pytest.skip("Shopify credentials are not configured.")

    connector = ShopifyConnector(settings)
    result = await connector.get_shop_and_scopes()
    assert result["shop"]["domain"].endswith(".myshopify.com")
    assert isinstance(result["granted_scopes"], list)
