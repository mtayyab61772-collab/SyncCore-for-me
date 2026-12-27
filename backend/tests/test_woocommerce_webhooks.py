import base64
import hashlib
import hmac
import json
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import woocommerce_webhooks as webhook_api
from app.api import workspaces as workspace_api
from app.core.auth import AuthenticatedIdentity
from pydantic import SecretStr
from app.connectors.woocommerce_webhooks import (
    WooCommerceWebhookAdapter,
    WooCommerceWebhookAuthenticationError,
    WooCommerceWebhookError,
)
from app.core.connector_contracts import ConnectionContext
from app.database import get_db_session
from app.models import (
    Base,
    IntegrationConnection,
    IntegrationEvent,
    IntegrationEventOutbox,
    Workspace,
    WorkspaceMember,
)
from app.services.secret_store import InMemorySecretStore


WEBHOOK_SECRET = "woocommerce-local-webhook-secret"
STORE_URL = "https://store.example.com"


def _context(connection_id=None, workspace_id=None, base_url=STORE_URL):
    return ConnectionContext(
        connection_id=connection_id or uuid4(),
        workspace_id=workspace_id or uuid4(),
        provider="woocommerce",
        external_account_id="store.example.com",
        configuration={"base_url": base_url},
    )


def _body(payload=None):
    value = payload or {
        "id": 123,
        "date_modified_gmt": "2026-12-24T08:00:00",
        "billing": {"email": "customer.private@example.com"},
        "line_items": [{"name": "Private product detail"}],
    }
    return json.dumps(value, separators=(",", ":")).encode()


def _headers(body, *, delivery="delivery-001", topic="product.updated", source=STORE_URL + "/"):
    signature = base64.b64encode(
        hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).digest()
    ).decode()
    return {
        "X-WC-Webhook-Signature": signature,
        "X-WC-Webhook-Delivery-ID": delivery,
        "X-WC-Webhook-Topic": topic,
        "X-WC-Webhook-Source": source,
    }


def test_woocommerce_webhook_adapter_normalizes_product_without_persisting_full_payload():
    context = _context()
    body = _body()
    adapter = WooCommerceWebhookAdapter(context, {"webhook_secret": WEBHOOK_SECRET})

    import asyncio
    envelope = asyncio.run(adapter.parse_webhook(_headers(body), body, context))

    assert envelope.provider == "woocommerce"
    assert envelope.entity_type == "product"
    assert envelope.external_record_id == "123"
    assert envelope.event_type == "product.updated"
    assert envelope.source_version == "2026-12-24T08:00:00"
    assert envelope.payload == {"id": "123", "topic": "product.updated"}
    assert "billing" not in envelope.payload
    assert envelope.schema_version == "woocommerce-webhook-v1"


def test_woocommerce_webhook_adapter_maps_order_topics_to_canonical_sales_order():
    context = _context()
    body = _body({"id": 456})
    adapter = WooCommerceWebhookAdapter(context, {"webhook_secret": WEBHOOK_SECRET})

    import asyncio
    envelope = asyncio.run(
        adapter.parse_webhook(
            _headers(body, topic="order.created", delivery="order-delivery-1"),
            body,
            context,
        )
    )

    assert envelope.entity_type == "sales_order"
    assert envelope.event_type == "sales_order.created"
    assert envelope.external_record_id == "456"


def test_woocommerce_webhook_adapter_rejects_bad_signature_and_wrong_source():
    context = _context()
    body = _body()
    adapter = WooCommerceWebhookAdapter(context, {"webhook_secret": WEBHOOK_SECRET})

    import asyncio
    bad_signature = _headers(body)
    bad_signature["X-WC-Webhook-Signature"] = "invalid"
    with pytest.raises(WooCommerceWebhookAuthenticationError, match="signature"):
        asyncio.run(adapter.parse_webhook(bad_signature, body, context))

    with pytest.raises(WooCommerceWebhookAuthenticationError, match="source"):
        asyncio.run(
            adapter.parse_webhook(
                _headers(body, source="https://attacker.example/"),
                body,
                context,
            )
        )


def test_woocommerce_webhook_adapter_rejects_unsupported_topic_context_and_body():
    context = _context()
    body = _body()
    adapter = WooCommerceWebhookAdapter(context, {"webhook_secret": WEBHOOK_SECRET})
    headers = _headers(body, topic="customer.created")

    import asyncio
    with pytest.raises(WooCommerceWebhookError, match="topic"):
        asyncio.run(adapter.parse_webhook(headers, body, context))

    foreign = _context(connection_id=uuid4())
    with pytest.raises(WooCommerceWebhookError, match="context"):
        asyncio.run(adapter.parse_webhook(_headers(body), body, foreign))

    with pytest.raises(WooCommerceWebhookError, match="record ID"):
        asyncio.run(
            adapter.parse_webhook(
                _headers(_body({"id": -3})),
                _body({"id": -3}),
                context,
            )
        )


async def _setup_api(monkeypatch, credentials=None, *, connection_status="connected"):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    store = InMemorySecretStore()
    credential_ref = "synccore://woocommerce/webhook-test"
    await store.put(credential_ref, credentials or {"webhook_secret": WEBHOOK_SECRET})

    async with session_factory() as session:
        workspace = Workspace(name="WooCommerce Webhook Test", slug="woo-webhook-test")
        session.add(workspace)
        await session.flush()
        connection = IntegrationConnection(
            workspace_id=workspace.id,
            provider="woocommerce",
            external_account_id="store.example.com",
            configuration_json={"base_url": STORE_URL},
            credential_ref=credential_ref,
            status=connection_status,
            sync_enabled=False,
        )
        session.add(connection)
        await session.commit()
        connection_id = connection.id

    async def override_db():
        async with session_factory() as session:
            yield session

    app = FastAPI()
    app.include_router(webhook_api.router)
    app.dependency_overrides[get_db_session] = override_db
    monkeypatch.setattr(webhook_api, "get_secret_store", lambda: store)
    return engine, session_factory, app, connection_id


@pytest.mark.asyncio
async def test_woocommerce_webhook_api_durably_queues_minimal_event_and_is_idempotent(monkeypatch):
    engine, factory, app, connection_id = await _setup_api(monkeypatch)
    body = _body()
    headers = _headers(body)

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            url = f"/api/v1/webhooks/woocommerce/{connection_id}"
            first = await client.post(url, content=body, headers=headers)
            assert first.status_code == 202, first.text
            first_payload = first.json()
            assert first_payload["accepted"] is True
            assert first_payload["duplicate"] is False
            assert first_payload["route"] == "product"

            second = await client.post(url, content=body, headers=headers)
            assert second.status_code == 202, second.text
            assert second.json()["duplicate"] is True
            assert second.json()["event_record_id"] == first_payload["event_record_id"]

            changed_delivery = _body({
                "id": 123,
                "date_modified_gmt": "2026-12-24T08:01:00",
                "billing": {"email": "changed@example.com"},
            })
            conflicting = await client.post(
                url,
                content=changed_delivery,
                headers=_headers(changed_delivery, delivery="delivery-001"),
            )
            assert conflicting.status_code == 409

        async with factory() as session:
            events = (await session.scalars(select(IntegrationEvent))).all()
            outbox = (await session.scalars(select(IntegrationEventOutbox))).all()
            assert len(events) == 1
            assert len(outbox) == 1
            assert events[0].workspace_id is not None
            assert events[0].connection_id == connection_id
            assert events[0].provider == "woocommerce"
            assert events[0].entity_type == "product"
            assert events[0].payload["payload"] == {
                "id": "123",
                "topic": "product.updated",
            }
            serialized = json.dumps(events[0].payload)
            assert "customer.private@example.com" not in serialized
            assert "Private product detail" not in serialized
            assert outbox[0].provider == "woocommerce"
            assert outbox[0].entity_type == "product"
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_woocommerce_webhook_api_rejects_invalid_signature_source_and_oversize(monkeypatch):
    engine, factory, app, connection_id = await _setup_api(monkeypatch)
    body = _body()

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            url = f"/api/v1/webhooks/woocommerce/{connection_id}"

            invalid = _headers(body)
            invalid["X-WC-Webhook-Signature"] = "invalid"
            response = await client.post(url, content=body, headers=invalid)
            assert response.status_code == 401

            wrong_source = _headers(body, delivery="delivery-source-mismatch", source="https://evil.example/")
            response = await client.post(url, content=body, headers=wrong_source)
            assert response.status_code == 401

            oversized = b"x" * (1_048_576 + 1)
            response = await client.post(url, content=oversized, headers=_headers(oversized))
            assert response.status_code == 413

        async with factory() as session:
            assert await session.scalar(select(func.count()).select_from(IntegrationEvent)) == 0
            assert await session.scalar(select(func.count()).select_from(IntegrationEventOutbox)) == 0
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_woocommerce_webhook_api_requires_configured_secret_and_verified_connection(monkeypatch):
    engine, factory, app, connection_id = await _setup_api(
        monkeypatch, credentials={"consumer_key": "ck_test", "consumer_secret": "cs_test"}
    )
    body = _body()

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            url = f"/api/v1/webhooks/woocommerce/{connection_id}"
            response = await client.post(url, content=body, headers=_headers(body))
            assert response.status_code == 503

        app.dependency_overrides.clear()
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()

    engine, factory, app, connection_id = await _setup_api(
        monkeypatch, connection_status="credentials_stored_unverified"
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post(
                f"/api/v1/webhooks/woocommerce/{connection_id}",
                content=body,
                headers=_headers(body),
            )
            assert response.status_code == 409
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()



@pytest.mark.asyncio
async def test_woocommerce_credential_rotation_preserves_webhook_secret_when_omitted(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    store = InMemorySecretStore()
    old_ref = "synccore://woocommerce/old-credential"
    await store.put(old_ref, {
        "consumer_key": "ck_old",
        "consumer_secret": "cs_old",
        "webhook_secret": WEBHOOK_SECRET,
    })
    monkeypatch.setattr(workspace_api, "get_secret_store", lambda: store)

    async with factory() as session:
        workspace = Workspace(name="WooCommerce Rotation", slug="woo-credential-rotation")
        session.add(workspace)
        await session.flush()
        member = WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="woo-owner",
            role="owner",
            status="active",
        )
        connection = IntegrationConnection(
            workspace_id=workspace.id,
            provider="woocommerce",
            external_account_id="store.example.com",
            configuration_json={"base_url": STORE_URL},
            credential_ref=old_ref,
            status="connected",
            sync_enabled=False,
        )
        session.add_all([member, connection])
        await session.commit()
        workspace_id = workspace.id
        connection_id = connection.id

    identity = AuthenticatedIdentity(subject="woo-owner", issuer="test-issuer")
    async with factory() as session:
        body = workspace_api.ConnectionCredentialsWrite(credentials={
            "consumer_key": SecretStr("ck_rotated"),
            "consumer_secret": SecretStr("cs_rotated"),
        })
        result = await workspace_api.store_connection_credentials(
            workspace_id, connection_id, body, identity, session
        )
        saved = await session.get(IntegrationConnection, connection_id)
        rotated_ref = saved.credential_ref
        assert result["credential_verified"] is False
        assert saved.status == "credentials_stored_unverified"
        assert saved.sync_enabled is False

    rotated = await store.get(rotated_ref)
    assert rotated["consumer_key"] == "ck_rotated"
    assert rotated["consumer_secret"] == "cs_rotated"
    assert rotated["webhook_secret"] == WEBHOOK_SECRET

    await engine.dispose()