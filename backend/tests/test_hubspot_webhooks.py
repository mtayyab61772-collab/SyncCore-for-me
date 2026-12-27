import asyncio
import base64
import hashlib
import hmac
import json
import time
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import hubspot_webhooks as webhook_api
from app.api import workspaces as workspace_api
from app.core.auth import AuthenticatedIdentity
from pydantic import SecretStr
from app.connectors.hubspot_webhooks import (
    MAX_HUBSPOT_WEBHOOK_BYTES,
    HubSpotWebhookAdapter,
    HubSpotWebhookAuthenticationError,
    HubSpotWebhookError,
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


WEBHOOK_SECRET = "hubspot-dev-app-client-secret"
PORTAL_ID = "12345678"
PUBLIC_ORIGIN = "https://sync.example.com"
CONNECTION_PATH = "/api/v1/webhooks/hubspot/"
EVENT_PATH = "/crm/v3/objects/contacts/123"


def _context(connection_id=None, workspace_id=None):
    return ConnectionContext(
        connection_id=connection_id or uuid4(),
        workspace_id=workspace_id or uuid4(),
        provider="hubspot",
        external_account_id=PORTAL_ID,
        configuration={},
    )


def _events(*, portal_id=PORTAL_ID, event_id=1001, subscription="contact.creation"):
    now_ms = int(time.time() * 1000)
    return [{
        "eventId": event_id,
        "subscriptionId": 321,
        "portalId": int(portal_id) if str(portal_id).isdigit() else portal_id,
        "appId": 98765,
        "occurredAt": now_ms,
        "subscriptionType": subscription,
        "attemptNumber": 0,
        "objectId": 123,
        "propertyName": "email",
        "propertyValue": "private@example.com",
    }]


def _signed_headers(body: bytes, request_uri: str, *, timestamp=None, secret=WEBHOOK_SECRET):
    timestamp = str(timestamp if timestamp is not None else int(time.time() * 1000))
    source = ("POST" + request_uri + body.decode("utf-8") + timestamp).encode("utf-8")
    signature = base64.b64encode(
        hmac.new(secret.encode("utf-8"), source, hashlib.sha256).digest()
    ).decode("ascii")
    return {
        "X-HubSpot-Signature-v3": signature,
        "X-HubSpot-Request-Timestamp": timestamp,
        "Content-Type": "application/json",
    }


def _body(items):
    return json.dumps(items, separators=(",", ":")).encode("utf-8")


def test_hubspot_v3_batch_normalizes_contact_and_company_events_without_properties():
    context = _context()
    uri = PUBLIC_ORIGIN + CONNECTION_PATH + str(context.connection_id)
    body = _body(
        _events(event_id=1001, subscription="contact.creation")
        + _events(event_id=1002, subscription="company.propertyChange")
    )
    adapter = HubSpotWebhookAdapter(
        context,
        {"webhook_secret": WEBHOOK_SECRET},
        request_uri=uri,
    )
    envelopes = asyncio.run(
        adapter.parse_webhook_batch(_signed_headers(body, uri), body, context)
    )

    assert len(envelopes) == 2
    assert envelopes[0].entity_type == "contact"
    assert envelopes[0].event_type == "contact.created"
    assert envelopes[0].external_record_id == "123"
    assert envelopes[1].entity_type == "company"
    assert envelopes[1].event_type == "company.updated"
    assert all(item.schema_version == "hubspot-webhook-v3" for item in envelopes)
    assert envelopes[0].payload == {
        "object_id": "123",
        "subscription_type": "contact.creation",
    }
    assert "private@example.com" not in json.dumps([item.to_dict() for item in envelopes])


def test_hubspot_v3_rejects_bad_signature_expired_timestamp_and_non_https_uri():
    context = _context()
    uri = PUBLIC_ORIGIN + CONNECTION_PATH + str(context.connection_id)
    body = _body(_events())
    adapter = HubSpotWebhookAdapter(
        context, {"webhook_secret": WEBHOOK_SECRET}, request_uri=uri
    )

    bad = _signed_headers(body, uri)
    bad["X-HubSpot-Signature-v3"] = "wrong"
    with pytest.raises(HubSpotWebhookAuthenticationError, match="signature"):
        asyncio.run(adapter.parse_webhook_batch(bad, body, context))

    expired = int(time.time() * 1000) - 300_001
    with pytest.raises(HubSpotWebhookAuthenticationError, match="five-minute"):
        asyncio.run(
            adapter.parse_webhook_batch(
                _signed_headers(body, uri, timestamp=expired), body, context
            )
        )

    with pytest.raises(HubSpotWebhookError, match="HTTPS"):
        HubSpotWebhookAdapter(
            context,
            {"webhook_secret": WEBHOOK_SECRET},
            request_uri="http://sync.example.com" + CONNECTION_PATH + str(context.connection_id),
        )


def test_hubspot_v3_rejects_wrong_portal_unsupported_subscription_duplicate_ids_and_context():
    context = _context()
    uri = PUBLIC_ORIGIN + CONNECTION_PATH + str(context.connection_id)
    adapter = HubSpotWebhookAdapter(
        context, {"webhook_secret": WEBHOOK_SECRET}, request_uri=uri
    )

    for items, message in [
        (_events(portal_id="99999999"), "portal"),
        (_events(subscription="deal.creation"), "subscription"),
        (_events(subscription="contact.deletion"), "subscription"),
        (_events() + _events(), "duplicate event ID"),
    ]:
        body = _body(items)
        with pytest.raises(HubSpotWebhookError, match=message):
            asyncio.run(
                adapter.parse_webhook_batch(_signed_headers(body, uri), body, context)
            )

    foreign = _context(connection_id=uuid4())
    with pytest.raises(HubSpotWebhookError, match="context"):
        asyncio.run(adapter.parse_webhook_batch(
            _signed_headers(_body(_events()), uri),
            _body(_events()),
            foreign,
        ))


def test_hubspot_v3_rejects_invalid_batch_shapes_and_oversize():
    context = _context()
    uri = PUBLIC_ORIGIN + CONNECTION_PATH + str(context.connection_id)
    adapter = HubSpotWebhookAdapter(
        context, {"webhook_secret": WEBHOOK_SECRET}, request_uri=uri
    )

    for payload in (b"{}", b"[]", _body(_events() * 101), b"not-json"):
        headers = _signed_headers(payload, uri)
        with pytest.raises(HubSpotWebhookError):
            asyncio.run(adapter.parse_webhook_batch(headers, payload, context))

    oversized = b" " * (MAX_HUBSPOT_WEBHOOK_BYTES + 1)
    with pytest.raises(HubSpotWebhookError, match="1 MiB"):
        asyncio.run(
            adapter.parse_webhook_batch(
                _signed_headers(oversized, uri), oversized, context
            )
        )


async def _setup_api(monkeypatch, credentials=None, *, connection_status="connected"):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    store = InMemorySecretStore()
    credential_ref = "synccore://hubspot/webhook-test"
    await store.put(
        credential_ref,
        credentials or {
            "private_app_token": "pat-test",
            "webhook_secret": WEBHOOK_SECRET,
        },
    )

    async with factory() as session:
        workspace = Workspace(name="HubSpot Webhook Test", slug="hubspot-webhook-test")
        session.add(workspace)
        await session.flush()
        connection = IntegrationConnection(
            workspace_id=workspace.id,
            provider="hubspot",
            external_account_id=PORTAL_ID,
            configuration_json={},
            credential_ref=credential_ref,
            status=connection_status,
            sync_enabled=False,
        )
        session.add(connection)
        await session.commit()
        connection_id = connection.id

    async def override_db():
        async with factory() as session:
            yield session

    app = FastAPI()
    app.include_router(webhook_api.router)
    app.dependency_overrides[get_db_session] = override_db
    monkeypatch.setattr(webhook_api, "get_secret_store", lambda: store)
    return engine, factory, app, connection_id


@pytest.mark.asyncio
async def test_hubspot_webhook_api_atomically_queues_batch_and_deduplicates(monkeypatch):
    engine, factory, app, connection_id = await _setup_api(monkeypatch)
    items = _events(event_id=1001) + _events(
        event_id=1002, subscription="company.creation"
    )
    body = _body(items)
    uri = PUBLIC_ORIGIN + CONNECTION_PATH + str(connection_id)
    headers = _signed_headers(body, uri)

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=PUBLIC_ORIGIN,
        ) as client:
            url = CONNECTION_PATH + str(connection_id)
            first = await client.post(url, content=body, headers=headers)
            assert first.status_code == 202, first.text
            payload = first.json()
            assert payload["accepted"] is True
            assert payload["received_events"] == 2
            assert payload["new_events"] == 2
            assert payload["duplicate_events"] == 0
            assert len(payload["event_record_ids"]) == 2

            duplicate = await client.post(url, content=body, headers=headers)
            assert duplicate.status_code == 202, duplicate.text
            assert duplicate.json()["duplicate"] is True
            assert duplicate.json()["new_events"] == 0
            assert duplicate.json()["event_record_ids"] == payload["event_record_ids"]

        async with factory() as session:
            events = (await session.scalars(select(IntegrationEvent))).all()
            outbox = (await session.scalars(select(IntegrationEventOutbox))).all()
            assert len(events) == 2
            assert len(outbox) == 2
            assert {row.entity_type for row in events} == {"contact", "company"}
            assert all(row.connection_id == connection_id for row in events)
            serialized = json.dumps([row.payload for row in events])
            assert "private@example.com" not in serialized
            assert all(row.provider == "hubspot" for row in outbox)
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_hubspot_webhook_api_rejects_bad_signature_portal_and_conflicting_event_id(monkeypatch):
    engine, factory, app, connection_id = await _setup_api(monkeypatch)
    uri = PUBLIC_ORIGIN + CONNECTION_PATH + str(connection_id)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=PUBLIC_ORIGIN,
        ) as client:
            url = CONNECTION_PATH + str(connection_id)
            body = _body(_events())
            bad = _signed_headers(body, uri)
            bad["X-HubSpot-Signature-v3"] = "invalid"
            response = await client.post(url, content=body, headers=bad)
            assert response.status_code == 401

            wrong_portal_body = _body(_events(portal_id="87654321", event_id=2001))
            response = await client.post(
                url,
                content=wrong_portal_body,
                headers=_signed_headers(wrong_portal_body, uri),
            )
            assert response.status_code == 401

            good_body = _body(_events(event_id=3001))
            response = await client.post(
                url, content=good_body, headers=_signed_headers(good_body, uri)
            )
            assert response.status_code == 202

            conflicting_body = _body(_events(
                event_id=3001,
                subscription="contact.propertyChange",
            ))
            response = await client.post(
                url,
                content=conflicting_body,
                headers=_signed_headers(conflicting_body, uri),
            )
            assert response.status_code == 409

        async with factory() as session:
            assert await session.scalar(select(func.count()).select_from(IntegrationEvent)) == 1
            assert await session.scalar(select(func.count()).select_from(IntegrationEventOutbox)) == 1
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_hubspot_webhook_api_requires_secret_verified_connection_and_body_limit(monkeypatch):
    engine, factory, app, connection_id = await _setup_api(
        monkeypatch, credentials={"private_app_token": "pat-only"}
    )
    uri = PUBLIC_ORIGIN + CONNECTION_PATH + str(connection_id)
    body = _body(_events())
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=PUBLIC_ORIGIN,
        ) as client:
            response = await client.post(
                CONNECTION_PATH + str(connection_id),
                content=body,
                headers=_signed_headers(body, uri),
            )
            assert response.status_code == 503
            oversized = b"x" * (MAX_HUBSPOT_WEBHOOK_BYTES + 1)
            response = await client.post(
                CONNECTION_PATH + str(connection_id),
                content=oversized,
                headers=_signed_headers(oversized, uri),
            )
            assert response.status_code == 413
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()

    engine, factory, app, connection_id = await _setup_api(
        monkeypatch, connection_status="credentials_stored_unverified"
    )
    uri = PUBLIC_ORIGIN + CONNECTION_PATH + str(connection_id)
    body = _body(_events())
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=PUBLIC_ORIGIN,
        ) as client:
            response = await client.post(
                CONNECTION_PATH + str(connection_id),
                content=body,
                headers=_signed_headers(body, uri),
            )
            assert response.status_code == 409
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()



@pytest.mark.asyncio
async def test_hubspot_credential_rotation_preserves_webhook_secret_when_omitted(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    store = InMemorySecretStore()
    old_ref = "synccore://hubspot/old-credential"
    await store.put(old_ref, {
        "private_app_token": "pat-old",
        "webhook_secret": WEBHOOK_SECRET,
    })
    monkeypatch.setattr(workspace_api, "get_secret_store", lambda: store)

    async with factory() as session:
        workspace = Workspace(name="HubSpot Rotation", slug="hubspot-credential-rotation")
        session.add(workspace)
        await session.flush()
        member = WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="hubspot-owner",
            role="owner",
            status="active",
        )
        connection = IntegrationConnection(
            workspace_id=workspace.id,
            provider="hubspot",
            external_account_id=PORTAL_ID,
            configuration_json={},
            credential_ref=old_ref,
            status="connected",
            sync_enabled=False,
        )
        session.add_all([member, connection])
        await session.commit()
        workspace_id = workspace.id
        connection_id = connection.id

    identity = AuthenticatedIdentity(subject="hubspot-owner", issuer="test-issuer")
    async with factory() as session:
        body = workspace_api.ConnectionCredentialsWrite(credentials={
            "private_app_token": SecretStr("pat-rotated"),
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
    assert rotated["private_app_token"] == "pat-rotated"
    assert rotated["webhook_secret"] == WEBHOOK_SECRET
    await engine.dispose()



def test_hubspot_v3_signature_uses_documented_percent_encoded_uri_canonicalization():
    context = _context()
    uri = PUBLIC_ORIGIN + "/hook%3Aevents?return%3Fvalue%3D1"
    canonical_uri = PUBLIC_ORIGIN + "/hook:events?return?value%3D1"
    body = _body(_events())
    timestamp = str(int(time.time() * 1000))
    source = ("POST" + canonical_uri + body.decode("utf-8") + timestamp).encode("utf-8")
    signature = base64.b64encode(
        hmac.new(WEBHOOK_SECRET.encode("utf-8"), source, hashlib.sha256).digest()
    ).decode("ascii")
    headers = {
        "X-HubSpot-Signature-v3": signature,
        "X-HubSpot-Request-Timestamp": timestamp,
    }
    adapter = HubSpotWebhookAdapter(
        context,
        {"webhook_secret": WEBHOOK_SECRET},
        request_uri=uri,
    )
    envelopes = asyncio.run(adapter.parse_webhook_batch(headers, body, context))
    assert len(envelopes) == 1
    assert envelopes[0].event_type == "contact.created"