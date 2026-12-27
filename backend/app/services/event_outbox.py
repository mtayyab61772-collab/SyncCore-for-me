"""Transactional outbox enqueueing and lease-based RabbitMQ relay."""
import asyncio
import logging
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, or_, select

from app.database import session_factory
from app.models import IntegrationEventOutbox, utc_now
from app.services.event_bus import ROUTES, event_kind, publish_events

logger = logging.getLogger(__name__)
DEFAULT_BATCH_SIZE = 25
DEFAULT_LEASE_SECONDS = 60


def _optional_uuid(value) -> UUID | None:
    if value in (None, ""):
        return None
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        raise ValueError("Workspace and connection IDs must be valid UUID values.") from None


def enqueue_event(
    session,
    event: dict,
    kind: str | None = None,
    *,
    event_key: str | None = None,
) -> IntegrationEventOutbox:
    """Stage a RabbitMQ publication in the caller's DB transaction."""
    resolved_kind = kind or event_kind(event)
    if resolved_kind not in ROUTES:
        raise ValueError(f"Unsupported event kind: {resolved_kind}")
    stable_event_key = event_key or event.get("_synccore_event_key") or event.get("event_id")
    if not isinstance(stable_event_key, str) or not stable_event_key.strip():
        raise ValueError("Event payload must contain a stable event key.")
    row = IntegrationEventOutbox(
        delivery_key=str(uuid4()),
        event_key=stable_event_key,
        event_kind=resolved_kind,
        payload=event,
        workspace_id=_optional_uuid(event.get("workspace_id")),
        connection_id=_optional_uuid(event.get("connection_id")),
        provider=str(event["provider"]) if event.get("provider") else None,
        entity_type=str(event["entity_type"]) if event.get("entity_type") else None,
        idempotency_key=str(event["idempotency_key"]) if event.get("idempotency_key") else None,
        status="pending",
        attempts=0,
        next_attempt_at=utc_now(),
    )
    session.add(row)
    return row


async def relay_outbox_once(
    batch_size: int = DEFAULT_BATCH_SIZE,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
) -> int:
    """Claim and publish due outbox records; safe for multiple relay workers.

    A crash after broker confirmation but before the DB update can cause a
    duplicate publication. Consumers therefore still need event idempotency.
    """
    if session_factory is None:
        return 0

    now = utc_now()
    async with session_factory() as session:
        due = or_(
            and_(
                IntegrationEventOutbox.status == "pending",
                IntegrationEventOutbox.next_attempt_at <= now,
            ),
            and_(
                IntegrationEventOutbox.status == "publishing",
                IntegrationEventOutbox.lease_until.is_not(None),
                IntegrationEventOutbox.lease_until <= now,
            ),
        )
        result = await session.scalars(
            select(IntegrationEventOutbox)
            .where(due)
            .order_by(IntegrationEventOutbox.created_at.asc())
            .limit(max(1, min(batch_size, 100)))
            .with_for_update(skip_locked=True)
        )
        claimed = []
        for row in result.all():
            token = str(uuid4())
            row.status = "publishing"
            row.attempts += 1
            row.lease_token = token
            row.lease_until = now + timedelta(seconds=max(10, lease_seconds))
            claimed.append({
                "id": row.id,
                "token": token,
                "delivery_key": row.delivery_key,
                "kind": row.event_kind,
                "event": dict(row.payload),
                "attempts": row.attempts,
            })
        if claimed:
            await session.commit()

    if not claimed:
        return 0

    try:
        results = await publish_events([
            {
                "delivery_key": item["delivery_key"],
                "kind": item["kind"],
                "event": item["event"],
            }
            for item in claimed
        ])
    except Exception as exc:
        message = f"{type(exc).__name__}: {str(exc)[:500]}"
        results = {item["delivery_key"]: message for item in claimed}

    published = 0
    for item in claimed:
        error = results.get(item["delivery_key"], "Publisher returned no confirmation result.")
        async with session_factory() as session:
            row = await session.scalar(
                select(IntegrationEventOutbox).where(
                    IntegrationEventOutbox.id == item["id"],
                    IntegrationEventOutbox.lease_token == item["token"],
                    IntegrationEventOutbox.status == "publishing",
                )
            )
            if row is None:
                continue
            row.lease_until = None
            row.lease_token = None
            if error is None:
                row.status = "published"
                row.published_at = utc_now()
                row.last_error = None
                published += 1
            else:
                row.status = "pending"
                delay = min(2 ** min(max(item["attempts"] - 1, 0), 10), 900)
                row.next_attempt_at = utc_now() + timedelta(seconds=delay)
                row.last_error = str(error)[:1000]
            await session.commit()
    return published


async def outbox_relay_loop(poll_interval_seconds: float = 1.0) -> None:
    while True:
        try:
            published = await relay_outbox_once()
            await asyncio.sleep(0.1 if published else poll_interval_seconds)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("SyncCore outbox relay iteration failed.")
            await asyncio.sleep(poll_interval_seconds)