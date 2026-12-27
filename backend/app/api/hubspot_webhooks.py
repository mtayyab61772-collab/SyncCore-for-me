"""Public, HubSpot signature-v3 webhook ingress."""
from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.hubspot_webhooks import (
    MAX_HUBSPOT_WEBHOOK_BYTES,
    HubSpotWebhookAdapter,
    HubSpotWebhookAuthenticationError,
    HubSpotWebhookError,
)
from app.database import get_db_session
from app.models import IntegrationConnection, IntegrationEvent
from app.services.event_bus import event_kind
from app.services.event_outbox import enqueue_event
from app.services.secret_store import SecretNotFound, SecretStoreError, get_secret_store
from app.services.workspace_connectors import _connection_context

router = APIRouter()


def _hubspot_delivery_key(workspace_id: UUID, connection_id: UUID, event_id: str) -> str:
    identity = f"{workspace_id}:{connection_id}:{event_id}"
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return f"hubspot:{digest}"


def _same_delivery(existing: IntegrationEvent, connection_id: UUID, envelope) -> bool:
    return (
        existing.connection_id == connection_id
        and existing.provider == "hubspot"
        and existing.entity_type == envelope.entity_type
        and existing.event_type == envelope.event_type
        and existing.external_record_id == envelope.external_record_id
        and existing.source_version == envelope.source_version
        and (existing.payload or {}).get("payload") == dict(envelope.payload)
    )


@router.post("/api/v1/webhooks/hubspot/{connection_id}", status_code=202)
async def receive_hubspot_webhook(
    connection_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Verify one HubSpot v3 request and atomically queue its event batch."""
    chunks: list[bytes] = []
    body_size = 0
    async for chunk in request.stream():
        body_size += len(chunk)
        if body_size > MAX_HUBSPOT_WEBHOOK_BYTES:
            raise HTTPException(status_code=413, detail="HubSpot webhook body exceeds the 1 MiB limit.")
        chunks.append(chunk)
    raw_body = b"".join(chunks)
    if not raw_body:
        raise HTTPException(status_code=400, detail="HubSpot webhook body is empty.")

    connection = await session.scalar(select(IntegrationConnection).where(
        IntegrationConnection.id == connection_id,
        IntegrationConnection.provider == "hubspot",
    ))
    if connection is None:
        raise HTTPException(status_code=404, detail="HubSpot workspace connection was not found.")
    if connection.status != "connected":
        raise HTTPException(status_code=409, detail="Verify the HubSpot connection before receiving webhooks.")
    if not connection.credential_ref:
        raise HTTPException(status_code=503, detail="HubSpot webhook credentials are not configured.")

    try:
        credentials = await get_secret_store().get(connection.credential_ref)
    except (SecretNotFound, SecretStoreError, OSError, ValueError):
        raise HTTPException(status_code=503, detail="HubSpot webhook credentials are unavailable.") from None
    if not isinstance(credentials.get("webhook_secret"), str) or not credentials["webhook_secret"].strip():
        raise HTTPException(status_code=503, detail="HubSpot app client secret is not configured for webhook verification.")

    try:
        context = _connection_context(connection)
        adapter = HubSpotWebhookAdapter(
            context,
            credentials,
            request_uri=str(request.url),
            request_method=request.method,
        )
        envelopes = await adapter.parse_webhook_batch(request.headers, raw_body, context)
    except HubSpotWebhookAuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from None
    except HubSpotWebhookError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except ValueError:
        raise HTTPException(status_code=400, detail="HubSpot webhook connection or request is invalid.") from None

    delivery_keys = {
        envelope.event_id: _hubspot_delivery_key(
            envelope.workspace_id,
            envelope.connection_id,
            envelope.event_id,
        )
        for envelope in envelopes
    }
    existing_rows = (await session.scalars(select(IntegrationEvent).where(
        IntegrationEvent.event_key.in_(list(delivery_keys.values())),
    ))).all()
    existing_by_key = {row.event_key: row for row in existing_rows}

    new_count = 0
    duplicate_count = 0
    event_record_ids: list[str] = []
    for envelope in envelopes:
        event_key = delivery_keys[envelope.event_id]
        existing = existing_by_key.get(event_key)
        if existing is not None:
            if not _same_delivery(existing, connection.id, envelope):
                raise HTTPException(status_code=409, detail="HubSpot event ID conflicts with a previously received event.")
            duplicate_count += 1
            event_record_ids.append(str(existing.id))
            continue

        normalized = envelope.to_dict()
        normalized["source"] = "hubspot"
        normalized["_synccore_event_key"] = event_key
        row = IntegrationEvent(
            event_key=event_key,
            event_type=envelope.event_type,
            source="hubspot",
            entity_id=envelope.external_record_id,
            payload=normalized,
            status="queued",
            workspace_id=connection.workspace_id,
            connection_id=connection.id,
            provider="hubspot",
            entity_type=envelope.entity_type,
            external_record_id=envelope.external_record_id,
            source_version=envelope.source_version,
            schema_version=envelope.schema_version,
            idempotency_key=envelope.idempotency_key,
            trace_id=envelope.trace_id,
            occurred_at=envelope.occurred_at,
        )
        session.add(row)
        enqueue_event(session, normalized, kind=event_kind(normalized), event_key=event_key)
        event_record_ids.append("pending")
        new_count += 1

    try:
        if new_count:
            await session.commit()
        else:
            await session.rollback()
    except IntegrityError:
        await session.rollback()
        # A concurrent delivery may have committed the same event IDs. Only
        # acknowledge it as a duplicate when every event can be reloaded.
        retry_rows = (await session.scalars(select(IntegrationEvent).where(
            IntegrationEvent.event_key.in_(list(delivery_keys.values())),
        ))).all()
        retry_by_key = {row.event_key: row for row in retry_rows}
        if len(retry_by_key) != len(envelopes):
            raise HTTPException(
                status_code=503,
                detail="HubSpot event batch could not be durably queued; retry the same request.",
            ) from None
        for envelope in envelopes:
            row = retry_by_key[delivery_keys[envelope.event_id]]
            if not _same_delivery(row, connection.id, envelope):
                raise HTTPException(status_code=409, detail="HubSpot event ID conflicts with a concurrently received event.") from None
        return {
            "accepted": True,
            "duplicate": True,
            "received_events": len(envelopes),
            "new_events": 0,
            "duplicate_events": len(envelopes),
            "delivery": "already_durably_queued",
            "event_record_ids": [str(retry_by_key[delivery_keys[item.event_id]].id) for item in envelopes],
        }

    # Reload all rows to return stable IDs for both new and duplicate events.
    stored_rows = (await session.scalars(select(IntegrationEvent).where(
        IntegrationEvent.event_key.in_(list(delivery_keys.values())),
    ))).all()
    stored_by_key = {row.event_key: row for row in stored_rows}
    return {
        "accepted": True,
        "duplicate": new_count == 0,
        "received_events": len(envelopes),
        "new_events": new_count,
        "duplicate_events": duplicate_count,
        "delivery": "durably_queued_for_publish",
        "event_record_ids": [
            str(stored_by_key[delivery_keys[item.event_id]].id)
            for item in envelopes
            if delivery_keys[item.event_id] in stored_by_key
        ],
    }