[Reading 45 lines from start (total: 45 lines, 0 remaining)]

from types import SimpleNamespace

import pytest

from app.event_worker import process_shopify_product_event


@pytest.mark.asyncio
async def test_product_webhook_is_held_when_global_write_gate_is_closed():
    settings = SimpleNamespace(sync_write_enabled=False, sap_write_enabled=True)
    event = {
        "topic": "products/update",
        "payload": {"id": 123, "title": "Demo product"},
    }
    assert await process_shopify_product_event(event, settings) == "awaiting_sap_write_enablement"


@pytest.mark.asyncio
async def test_product_webhook_is_held_when_sap_write_gate_is_closed():
    settings = SimpleNamespace(sync_write_enabled=True, sap_write_enabled=False)
    event = {
        "topic": "products/create",
        "payload": {"id": 456, "title": "Demo product"},
    }
    assert await process_shopify_product_event(event, settings) == "awaiting_sap_write_enablement"


@pytest.mark.asyncio
async def test_product_webhook_remains_read_only_even_when_write_flags_are_true():
    settings = SimpleNamespace(sync_write_enabled=True, sap_write_enabled=True)
    event = {
        "event_id": "shopify:test-delivery",
        "event_type": "product.webhook",
        "source": "shopify",
        "topic": "products/update",
        "payload": {"id": 789, "title": "Demo product"},
    }
    assert await process_shopify_product_event(event, settings) == "awaiting_sap_write_enablement"


@pytest.mark.asyncio
async def test_product_webhook_rejects_missing_payload():
    settings = SimpleNamespace(sync_write_enabled=True, sap_write_enabled=True)
    with pytest.raises(ValueError, match="missing a valid product payload"):
        await process_shopify_product_event({"topic": "products/update", "payload": {}}, settings)
