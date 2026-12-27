import uuid
from datetime import datetime, timezone
from typing import Any

import aio_pika
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db_session
from app.models import IntegrationEvent, IntegrationEventOutbox
from app.services.event_bus import ROUTES, declare_topology
from app.services.event_outbox import enqueue_event

router = APIRouter(prefix="/api/v1/events", tags=["event-processing"])


class PhaseOneEventRequest(BaseModel):
    event_type: str = Field(default="order.test", pattern=r"^(product|inventory|order|fulfillment)\.test$")
    entity_id: str = "PHASE1-TEST"
    simulate_failure: bool = False


def event_view(row: IntegrationEvent) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "event_key": row.event_key,
        "event_type": row.event_type,
        "source": row.source,
        "entity_id": row.entity_id,
        "status": row.status,
        "attempts": row.attempts,
        "last_error": row.last_error,
        "received_at": row.received_at.isoformat() if row.received_at else None,
        "processed_at": row.processed_at.isoformat() if row.processed_at else None,
        "recovered_at": row.recovered_at.isoformat() if row.recovered_at else None,
    }


@router.get("/status")
async def event_status(session: AsyncSession = Depends(get_db_session)):
    rows = (await session.scalars(select(IntegrationEvent))).all()
    counts = {
        key: 0
        for key in [
            "queued", "processing", "pipeline_processed",
            "retrying", "dead_letter",
            "dead_letter_pending", "publish_failed",
        ]
    }
    for row in rows:
        counts[row.status] = counts.get(row.status, 0) + 1

    outbox_counts = {key: 0 for key in ["pending", "publishing", "published"]}
    result = await session.execute(
        select(IntegrationEventOutbox.status, func.count())
        .group_by(IntegrationEventOutbox.status)
    )
    for status, count in result.all():
        outbox_counts[status] = count

    settings = get_settings()
    broker = "unavailable"
    queue_metrics = []
    if settings.rabbitmq_url:
        try:
            connection = await aio_pika.connect_robust(settings.rabbitmq_url, timeout=3)
            try:
                channel = await connection.channel()
                topology = await declare_topology(channel)
                for kind, configured in topology.items():
                    for queue_role, queue in configured.items():
                        result = queue.declaration_result
                        queue_name = (
                            f"{kind}.events" if queue_role == "main"
                            else f"{kind}.dead" if queue_role == "dead"
                            else f"{kind}.retry"
                        )
                        queue_metrics.append({
                            "name": queue_name,
                            "messages_ready": result.message_count,
                            "consumers": result.consumer_count,
                        })
                broker = "connected"
            finally:
                await connection.close()
        except Exception:
            broker = "unavailable"
    else:
        broker = "not_configured"

    return {
        "broker": broker,
        "counts": counts,
        "outbox_counts": outbox_counts,
        "outbox_pending": outbox_counts["pending"] + outbox_counts["publishing"],
        "total_events": len(rows),
        "queues": list(ROUTES.values()),
        "queue_metrics": queue_metrics,
        "dead_letter_queues": [f"{key}.dead" for key in ROUTES],
    }


@router.get("")
async def list_events(limit: int = 100, session: AsyncSession = Depends(get_db_session)):
    rows = (
        await session.scalars(
            select(IntegrationEvent)
            .order_by(IntegrationEvent.received_at.desc())
            .limit(min(max(limit, 1), 250))
        )
    ).all()
    return {"events": [event_view(row) for row in rows]}


@router.post("/test", status_code=202)
async def publish_test_event(body: PhaseOneEventRequest, session: AsyncSession = Depends(get_db_session)):
    event_id = str(uuid.uuid4())
    payload = {
        "event_id": event_id,
        "event_type": body.event_type,
        "source": "test",
        "entity_id": body.entity_id,
        "payload": {"test": True},
        "simulate_failure": body.simulate_failure,
    }
    row = IntegrationEvent(
        event_key=event_id,
        event_type=body.event_type,
        source="test",
        entity_id=body.entity_id,
        payload=payload,
        status="queued",
    )
    session.add(row)
    enqueue_event(session, payload)
    # The business event and its outgoing broker message are committed atomically.
    await session.commit()
    await session.refresh(row)
    return {
        "accepted": True,
        "event": event_view(row),
        "delivery": "durably_queued_for_publish",
    }


@router.post("/{event_id}/retry", status_code=202)
async def retry_event(event_id: uuid.UUID, session: AsyncSession = Depends(get_db_session)):
    row = await session.scalar(select(IntegrationEvent).where(IntegrationEvent.id == event_id))
    if row is None:
        raise HTTPException(status_code=404, detail="Event not found.")
    if row.status not in {"dead_letter", "publish_failed"}:
        raise HTTPException(
            status_code=409,
            detail="Only failed or dead-lettered events can be requeued.",
        )
    payload = dict(row.payload)
    payload["simulate_failure"] = False
    payload["event_id"] = row.event_key
    row.status = "queued"
    row.last_error = None
    row.recovered_at = datetime.now(timezone.utc)
    enqueue_event(session, payload)
    await session.commit()
    await session.refresh(row)
    return {
        "accepted": True,
        "event": event_view(row),
        "delivery": "durably_queued_for_publish",
    }