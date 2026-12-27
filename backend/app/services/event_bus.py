"""RabbitMQ topology and confirmed publishing for SyncCore events."""
import json
import re
from typing import Any

import aio_pika
from aio_pika import DeliveryMode, ExchangeType, Message

from app.config import get_settings

EXCHANGE = "synccore.events"
DLX = "synccore.dead"
ROUTES = {
    "product": "product.events",
    "inventory": "inventory.events",
    "order": "order.events",
    "fulfillment": "fulfillment.events",
    # Provider-neutral CRM, accounting, warehouse and other record events.
    "record": "record.events",
}


def event_kind(event: dict[str, Any]) -> str:
    event_type = str(event.get("event_type", ""))
    prefix = event_type.split(".", 1)[0]
    if prefix in ROUTES and prefix != "record":
        return prefix
    entity_type = str(event.get("entity_type", ""))
    if (
        entity_type
        and re.fullmatch(r"[a-z][a-z0-9_.-]{0,39}", entity_type)
        and event_type.startswith(entity_type + ".")
    ):
        return "record"
    raise ValueError(f"Unsupported event type or entity: {event_type or 'missing'}")


async def declare_topology(channel: aio_pika.abc.AbstractChannel) -> dict[str, Any]:
    events = await channel.declare_exchange(EXCHANGE, ExchangeType.DIRECT, durable=True)
    dead = await channel.declare_exchange(DLX, ExchangeType.DIRECT, durable=True)
    queues: dict[str, Any] = {}
    for kind, routing_key in ROUTES.items():
        queue = await channel.declare_queue(
            routing_key,
            durable=True,
            arguments={
                "x-dead-letter-exchange": DLX,
                "x-dead-letter-routing-key": f"{kind}.dead",
            },
        )
        await queue.bind(events, routing_key=routing_key)
        dead_queue = await channel.declare_queue(f"{kind}.dead", durable=True)
        await dead_queue.bind(dead, routing_key=f"{kind}.dead")
        retry_queue = await channel.declare_queue(
            f"{kind}.retry",
            durable=True,
            arguments={
                "x-message-ttl": 15000,
                "x-dead-letter-exchange": EXCHANGE,
                "x-dead-letter-routing-key": routing_key,
            },
        )
        queues[kind] = {"main": queue, "dead": dead_queue, "retry": retry_queue}
    return queues


async def publish_events(items: list[dict[str, Any]]) -> dict[str, str | None]:
    """Publish a batch using one confirmed connection."""
    if not items:
        return {}
    settings = get_settings()
    if not settings.rabbitmq_url:
        raise RuntimeError("RABBITMQ_URL is not configured")

    connection = await aio_pika.connect_robust(settings.rabbitmq_url, timeout=5)
    results: dict[str, str | None] = {}
    try:
        channel = await connection.channel(publisher_confirms=True)
        await declare_topology(channel)
        exchange = await channel.get_exchange(EXCHANGE)
        for item in items:
            delivery_key = str(item["delivery_key"])
            event = item["event"]
            kind = str(item["kind"])
            routing_key = ROUTES.get(kind)
            if not routing_key:
                results[delivery_key] = f"Unsupported event kind: {kind}"
                continue
            headers = {
                "attempt": 0,
                "delivery_key": delivery_key,
            }
            # Routing headers aid operations; the full identity remains in the body.
            for field in ("workspace_id", "connection_id", "provider", "entity_type", "idempotency_key", "trace_id"):
                if event.get(field) is not None:
                    headers[field] = str(event[field])
            try:
                await exchange.publish(
                    Message(
                        body=json.dumps(event, separators=(",", ":")).encode(),
                        content_type="application/json",
                        delivery_mode=DeliveryMode.PERSISTENT,
                        message_id=str(event.get("_synccore_event_key") or event.get("event_id") or delivery_key),
                        headers=headers,
                    ),
                    routing_key=routing_key,
                    mandatory=True,
                )
                results[delivery_key] = None
            except Exception as exc:
                results[delivery_key] = f"{type(exc).__name__}: {str(exc)[:500]}"
    finally:
        await connection.close()
    return results


async def publish_event(event: dict[str, Any], kind: str | None = None) -> None:
    """Compatibility helper for one-off confirmed publication."""
    resolved_kind = kind or event_kind(event)
    delivery_key = str(event.get("event_id") or "sync-core-event")
    results = await publish_events(
        [{"delivery_key": delivery_key, "event": event, "kind": resolved_kind}]
    )
    error = results.get(delivery_key)
    if error:
        raise RuntimeError(f"RabbitMQ did not confirm event publication: {error}")