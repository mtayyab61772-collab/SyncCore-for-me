import asyncio
import json
import logging
from datetime import datetime, timezone

import aio_pika
from sqlalchemy import select

from app.config import get_settings
from app.database import init_db, session_factory, close_db
from app.models import IntegrationEvent
from app.services.event_bus import declare_topology
from app.services.event_outbox import outbox_relay_loop
from app.services.event_sync_routing import enqueue_workspace_event_sync_triggers

logger = logging.getLogger(__name__)
TERMINAL_EVENT_STATUSES = {"pipeline_processed"}


async def mark_event(event_key: str, status: str, attempts: int, error: str | None = None):
    if session_factory is None:
        return
    async with session_factory() as session:
        row = await session.scalar(
            select(IntegrationEvent).where(IntegrationEvent.event_key == event_key)
        )
        if row:
            row.status = status
            row.attempts = max(row.attempts, attempts)
            row.last_error = error[:1000] if error else None
            if status == "pipeline_processed":
                row.processed_at = datetime.now(timezone.utc)
            await session.commit()


async def event_is_terminal(event_key: str) -> bool:
    """Avoid re-running already completed events after broker redelivery."""
    if session_factory is None:
        return False
    async with session_factory() as session:
        row = await session.scalar(
            select(IntegrationEvent).where(IntegrationEvent.event_key == event_key)
        )
        return bool(row and row.status in TERMINAL_EVENT_STATUSES)


async def consume_main(kind: str, queue, publish_channel):
    async with queue.iterator() as messages:
        async for message in messages:
            event = {}
            event_key = "unknown"
            attempt = 1
            try:
                event = json.loads(message.body)
                event_key = str(event.get("_synccore_event_key") or event["event_id"])
                attempt = int((message.headers or {}).get("attempt", 0)) + 1

                if await event_is_terminal(event_key):
                    await message.ack()
                    continue

                await mark_event(event_key, "processing", attempt)
                if event.get("simulate_failure"):
                    raise RuntimeError("Simulated failure: test event requested a retry")

                event_type = str(event.get("event_type", ""))
                if kind == "record":
                    entity_type = str(event.get("entity_type", ""))
                    if not entity_type or not event_type.startswith(entity_type + "."):
                        raise ValueError("Generic record event type must match its entity_type.")
                elif not event_type.startswith(kind + "."):
                    raise ValueError("Event type does not match its queue")

                # Workspace event routes create durable preview intents only.
                # Destination writes remain behind the separate approval gate.
                await enqueue_workspace_event_sync_triggers(event_key, event)

                # This records successful envelope validation and routing only.
                # It does not claim that a destination business record was written.
                await mark_event(event_key, "pipeline_processed", attempt)
                await message.ack()
            except Exception as exc:
                event_key = str(event.get("_synccore_event_key") or event.get("event_id", event_key))
                attempt = int((message.headers or {}).get("attempt", attempt - 1)) + 1
                if attempt < 5:
                    await mark_event(event_key, "retrying", attempt, str(exc))
                    retry_message = aio_pika.Message(
                        message.body,
                        content_type="application/json",
                        delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                        message_id=event_key,
                        headers={"attempt": attempt},
                    )
                    await publish_channel.default_exchange.publish(
                        retry_message,
                        routing_key=f"{kind}.retry",
                        mandatory=True,
                    )
                    await message.ack()
                else:
                    await mark_event(event_key, "dead_letter_pending", attempt, str(exc))
                    await message.reject(requeue=False)


async def consume_dead(kind: str, queue):
    async with queue.iterator() as messages:
        async for message in messages:
            try:
                event = json.loads(message.body)
                event_key = str(event.get("_synccore_event_key") or event.get("event_id", ""))
                await mark_event(
                    event_key,
                    "dead_letter",
                    int((message.headers or {}).get("attempt", 5)),
                    "Maximum attempts reached; message archived from RabbitMQ DLQ to PostgreSQL.",
                )
                await message.ack()
            except Exception:
                await message.nack(requeue=True)
                await asyncio.sleep(2)


async def run():
    settings = get_settings()
    if not settings.rabbitmq_url:
        raise RuntimeError("RABBITMQ_URL is not configured")
    await init_db()
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    channel = await connection.channel(publisher_confirms=True)
    await channel.set_qos(prefetch_count=10)
    queues = await declare_topology(channel)

    tasks = []
    for kind, configured in queues.items():
        tasks.append(asyncio.create_task(consume_main(kind, configured["main"], channel)))
        tasks.append(asyncio.create_task(consume_dead(kind, configured["dead"])))
    tasks.append(asyncio.create_task(outbox_relay_loop()))

    logger.info("SyncCore event consumers and transactional outbox relay are online.")
    print(
        "SyncCore RabbitMQ workers online. Workspace-aware envelopes, generic record routing "
        "and transactional outbox are active; no unauthorized business writes are enabled.",
        flush=True,
    )
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await connection.close()
        await close_db()


if __name__ == "__main__":
    asyncio.run(run())