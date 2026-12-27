from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models import IntegrationEvent, IntegrationEventOutbox, utc_now
from app.services import event_outbox


@pytest.mark.asyncio
async def test_event_and_outbox_can_be_committed_in_one_transaction(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'outbox.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(
            lambda sync_connection: IntegrationEvent.__table__.create(sync_connection, checkfirst=True)
        )
        await connection.run_sync(
            lambda sync_connection: IntegrationEventOutbox.__table__.create(sync_connection, checkfirst=True)
        )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(event_outbox, "session_factory", factory)

    payload = {
        "event_id": "event-transaction-1",
        "event_type": "order.test",
        "source": "test",
        "entity_id": "order-1",
    }
    async with factory() as session:
        session.add(IntegrationEvent(
            event_key=payload["event_id"],
            event_type=payload["event_type"],
            source="test",
            entity_id="order-1",
            payload=payload,
            status="queued",
        ))
        outbox_row = event_outbox.enqueue_event(session, payload)
        await session.commit()
        outbox_id = outbox_row.id

    async with factory() as session:
        event = await session.scalar(select(IntegrationEvent).where(
            IntegrationEvent.event_key == payload["event_id"]
        ))
        staged = await session.get(IntegrationEventOutbox, outbox_id)
        assert event is not None
        assert staged is not None
        assert staged.status == "pending"
        assert staged.event_kind == "order"
        assert staged.payload == payload

    await engine.dispose()


@pytest.mark.asyncio
async def test_outbox_retries_failed_publish_then_marks_confirmed_delivery(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'outbox-retry.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(
            lambda sync_connection: IntegrationEvent.__table__.create(sync_connection, checkfirst=True)
        )
        await connection.run_sync(
            lambda sync_connection: IntegrationEventOutbox.__table__.create(sync_connection, checkfirst=True)
        )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(event_outbox, "session_factory", factory)

    payload = {
        "event_id": "event-retry-1",
        "event_type": "product.test",
        "source": "test",
        "entity_id": "product-1",
    }
    async with factory() as session:
        row = event_outbox.enqueue_event(session, payload)
        await session.commit()
        outbox_id = row.id

    async def failed_publish(items):
        return {items[0]["delivery_key"]: "broker temporarily unavailable"}

    monkeypatch.setattr(event_outbox, "publish_events", failed_publish)
    assert await event_outbox.relay_outbox_once() == 0

    async with factory() as session:
        row = await session.get(IntegrationEventOutbox, outbox_id)
        assert row.status == "pending"
        assert row.attempts == 1
        assert "temporarily unavailable" in row.last_error
        row.next_attempt_at = utc_now() - timedelta(seconds=1)
        await session.commit()

    async def confirmed_publish(items):
        assert items[0]["event"]["event_id"] == payload["event_id"]
        return {items[0]["delivery_key"]: None}

    monkeypatch.setattr(event_outbox, "publish_events", confirmed_publish)
    assert await event_outbox.relay_outbox_once() == 1

    async with factory() as session:
        row = await session.get(IntegrationEventOutbox, outbox_id)
        assert row.status == "published"
        assert row.attempts == 2
        assert row.published_at is not None
        assert row.last_error is None

    await engine.dispose()


@pytest.mark.asyncio
async def test_outbox_recovers_expired_publishing_lease(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'outbox-lease.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(
            lambda sync_connection: IntegrationEvent.__table__.create(sync_connection, checkfirst=True)
        )
        await connection.run_sync(
            lambda sync_connection: IntegrationEventOutbox.__table__.create(sync_connection, checkfirst=True)
        )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(event_outbox, "session_factory", factory)

    payload = {
        "event_id": "event-lease-1",
        "event_type": "inventory.test",
        "source": "test",
        "entity_id": "sku-1",
    }
    async with factory() as session:
        row = event_outbox.enqueue_event(session, payload)
        row.status = "publishing"
        row.lease_until = utc_now() - timedelta(seconds=1)
        row.lease_token = "expired-worker-token"
        await session.commit()
        outbox_id = row.id

    async def confirmed_publish(items):
        return {items[0]["delivery_key"]: None}

    monkeypatch.setattr(event_outbox, "publish_events", confirmed_publish)
    assert await event_outbox.relay_outbox_once() == 1

    async with factory() as session:
        row = await session.get(IntegrationEventOutbox, outbox_id)
        assert row.status == "published"
        assert row.attempts == 1
        assert row.lease_until is None
        assert row.lease_token is None

    await engine.dispose()