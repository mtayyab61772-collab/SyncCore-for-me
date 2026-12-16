[Reading 151 lines from start (total: 151 lines, 0 remaining)]

import asyncio
import json
from datetime import datetime, timezone

import aio_pika
from sqlalchemy import select

from app.config import get_settings
from app.database import init_db, session_factory, close_db
from app.models import IntegrationEvent
from app.services.event_bus import declare_topology


async def mark_event(event_key: str, status: str, attempts: int, error: str | None = None):
    if session_factory is None:
        return
    async with session_factory() as session:
        row = await session.scalar(select(IntegrationEvent).where(IntegrationEvent.event_key == event_key))
        if row:
            row.status = status
            row.attempts = max(row.attempts, attempts)
            row.last_error = error[:1000] if error else None
            if status == "pipeline_processed":
                row.processed_at = datetime.now(timezone.utc)
            await session.commit()


async def process_shopify_product_event(event: dict, settings) -> str:
    """Validate and safely park Shopify events until an SAP write-capable tenant exists.

    The current SAP Business Accelerator Hub sandbox is read-only. This worker
    deliberately performs no SAP or other ERP business-record writes.
    """
    raw_payload = event.get("payload")
    if isinstance(raw_payload, dict) and isinstance(raw_payload.get("payload"), dict):
        product_payload = raw_payload.get("payload")
        topic = str(event.get("topic") or raw_payload.get("topic") or "").lower().strip()
    else:
        product_payload = raw_payload
        topic = str(event.get("topic") or "").lower().strip()

    if not isinstance(product_payload, dict) or not product_payload.get("id"):
        raise ValueError("Shopify product event is missing a valid product payload.")
    if topic not in {"products/create", "products/update"}:
        raise ValueError(f"Unsupported Shopify product topic: {topic or 'missing'}.")

    # Both explicit controls must be enabled in a future authorized SAP write release.
    if not settings.sync_write_enabled or not settings.sap_write_enabled:
        return "awaiting_sap_write_enablement"
    # No write implementation is intentionally exposed by the read-only sandbox connector.
    return "awaiting_sap_write_enablement"


async def consume_main(kind: str, queue, publish_channel, settings):
    async with queue.iterator() as messages:
        async for message in messages:
            event = {}
            event_key = "unknown"
            attempt = 1
            try:
                event = json.loads(message.body)
                event_key = str(event["event_id"])
                attempt = int((message.headers or {}).get("attempt", 0)) + 1
                await mark_event(event_key, "processing", attempt)

                if event.get("simulate_failure"):
                    raise RuntimeError("Simulated failure: test event requested a retry")
                if not str(event.get("event_type", "")).startswith(kind + "."):
                    raise ValueError("Event type does not match its queue")

                if kind == "product" and event.get("source") == "shopify" and event.get("event_type") == "product.webhook":
                    result = await process_shopify_product_event(event, settings)
                    if result == "awaiting_sap_write_enablement":
                        await mark_event(
                            event_key,
                            "awaiting_sap_write_enablement",
                            attempt,
                            "SAP sandbox is read-only. No SAP business record write was attempted.",
                        )
                        await message.ack()
                        continue

                await mark_event(event_key, "pipeline_processed", attempt)
                await message.ack()
            except Exception as exc:
                event_key = str(event.get("event_id", event_key))
                attempt = int((message.headers or {}).get("attempt", attempt - 1)) + 1
                if attempt < 5:
                    await mark_event(event_key, "retrying", attempt, str(exc))
                    await publish_channel.default_exchange.publish(
                        aio_pika.Message(
                            message.body,
                            content_type="application/json",
                            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                            message_id=event_key,
                            headers={"attempt": attempt},
                        ),
                        routing_key=f"{kind}.retry",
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
                await mark_event(
                    str(event.get("event_id", "")),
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
        tasks.append(asyncio.create_task(consume_main(kind, configured["main"], channel, settings)))
        tasks.append(asyncio.create_task(consume_dead(kind, configured["dead"])))
    print(
        "SyncCore RabbitMQ workers online. Shopify product events are validated and held safely; "
        "SAP business writes remain unavailable while the configured sandbox is read-only.",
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
