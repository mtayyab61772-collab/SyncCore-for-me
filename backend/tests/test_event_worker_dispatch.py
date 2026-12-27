import json
from unittest.mock import AsyncMock

import pytest

from app import event_worker


class _Message:
    def __init__(self, event):
        self.body = json.dumps(event).encode("utf-8")
        self.headers = {}
        self.ack = AsyncMock()


class _Queue:
    def __init__(self, message):
        self.message = message
        self.sent = False

    def iterator(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.sent:
            raise StopAsyncIteration
        self.sent = True
        return self.message


@pytest.mark.asyncio
async def test_record_worker_routes_workspace_sync_trigger_without_provider_write(monkeypatch):
    event = {
        "event_id": "provider-event-1",
        "event_type": "product.updated",
        "entity_type": "product",
        "source": "test_provider",
        "payload": {"id": "product-1"},
    }
    message = _Message(event)
    queue = _Queue(message)
    route_trigger = AsyncMock()
    monkeypatch.setattr(event_worker, "event_is_terminal", AsyncMock(return_value=False))
    monkeypatch.setattr(event_worker, "mark_event", AsyncMock())
    monkeypatch.setattr(event_worker, "enqueue_workspace_event_sync_triggers", route_trigger)

    await event_worker.consume_main("record", queue, publish_channel=object())

    route_trigger.assert_awaited_once_with("provider-event-1", event)
    message.ack.assert_awaited_once()


@pytest.mark.asyncio
async def test_record_worker_rejects_event_type_that_does_not_match_entity(monkeypatch):
    event = {
        "event_id": "provider-event-2",
        "event_type": "order.updated",
        "entity_type": "product",
        "source": "test_provider",
        "payload": {"id": "product-1"},
    }
    message = _Message(event)
    queue = _Queue(message)
    route_trigger = AsyncMock()
    publish = AsyncMock()
    channel = type("Channel", (), {"default_exchange": type("Exchange", (), {"publish": publish})()})()
    monkeypatch.setattr(event_worker, "event_is_terminal", AsyncMock(return_value=False))
    monkeypatch.setattr(event_worker, "mark_event", AsyncMock())
    monkeypatch.setattr(event_worker, "enqueue_workspace_event_sync_triggers", route_trigger)

    await event_worker.consume_main("record", queue, publish_channel=channel)

    route_trigger.assert_not_awaited()
    publish.assert_awaited_once()
    message.ack.assert_awaited_once()
