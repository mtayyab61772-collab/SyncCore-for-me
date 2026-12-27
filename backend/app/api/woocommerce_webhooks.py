"""Public, signature-authenticated WooCommerce webhook ingress."""
from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.woocommerce_webhooks import (
    MAX_WOOCOMMERCE_WEBHOOK_BYTES,
    WooCommerceWebhookAdapter,
    WooCommerceWebhookAuthenticationError,
    WooCommerceWebhookError,
)
from app.core.connector_contracts import ConnectionContext
from app.database import get_db_session
from app.models import IntegrationConnection, IntegrationEvent
from app.services.event_bus import event_kind
from app.services.event_outbox import enqueue_event
from app.services.secret_store import (
    SecretNotFound,
    SecretStoreError,
    get_secret_store,
)

router = APIRouter()


def _connection_context(connection: IntegrationConnection) -> ConnectionContext:
    configuration = connection.configuration_json or {}
    if not isinstance(configuration, dict):
        raise HTTPException(status_code=409, detail="WooCommerce connection configuration is invalid.")
    return ConnectionContext(
        connection_id=connection.id,
        workspace_id=connection.workspace_id,
        provider=connection.provider,
        external_account_id=connection.external_account_id,
        configuration=dict(configuration),
        credential_ref=connection.credential_ref,
    )


@router.post("/api/v1/webhooks/woocommerce/{connection_id}", status_code=202)
async def receive_woocommerce_webhook(
    connection_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Authenticate and enqueue a WooCommerce delivery for one verified store.

    The connection UUID selects the workspace-owned credential record. The
    WooCommerce HMAC and source URL authenticate the delivery; no user JWT is
    accepted or required. The raw request body is never stored in the event.
    """
    body_chunks: list[bytes] = []
    body_size = 0
    async for chunk in request.stream():
        body_size += len(chunk)
        if body_size > MAX_WOOCOMMERCE_WEBHOOK_BYTES:
            raise HTTPException(status_code=413, detail="WooCommerce webhook body exceeds the 1 MiB limit.")
        body_chunks.append(chunk)
    raw_body = b"".join(body_chunks)
    if not raw_body:
        raise HTTPException(status_code=400, detail="WooCommerce webhook body is empty.")

    connection = await session.scalar(select(IntegrationConnection).where(
        IntegrationConnection.id == connection_id,
        IntegrationConnection.provider == "woocommerce",
    ))
    if connection is None:
        raise HTTPException(status_code=404, detail="WooCommerce workspace connection was not found.")
    if connection.status != "connected":
        raise HTTPException(status_code=409, detail="Verify the WooCommerce connection before receiving webhooks.")
    if not connection.credential_ref:
        raise HTTPException(status_code=503, detail="WooCommerce webhook credentials are not configured.")

    try:
        store = get_secret_store()
        credentials = await store.get(connection.credential_ref)
    except (SecretNotFound, SecretStoreError, OSError, ValueError):
        raise HTTPException(status_code=503, detail="WooCommerce webhook credentials are unavailable.") from None

    if not credentials.get("webhook_secret", "").strip():
        raise HTTPException(
            status_code=503,
            detail="WooCommerce webhook secret is not configured for this connection.",
        )

    try:
        adapter = WooCommerceWebhookAdapter(_connection_context(connection), credentials)
        envelope = await adapter.parse_webhook(request.headers, raw_body, _connection_context(connection))
    except WooCommerceWebhookAuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from None
    except WooCommerceWebhookError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except ValueError:
        # Do not disclose URL, secret or provider credential parsing details.
        raise HTTPException(status_code=400, detail="WooCommerce webhook configuration or payload is invalid.") from None

    normalized = envelope.to_dict()
    normalized["source"] = "woocommerce"
    delivery_identity = f"{connection.workspace_id}:{connection.id}:{envelope.event_id}"
    delivery_digest = hashlib.sha256(delivery_identity.encode("utf-8")).hexdigest()
    # Stable per provider delivery ID, even if a later retry carries altered
    # source-version metadata. A conflicting reuse is rejected, never enqueued.
    event_key = f"woocommerce:{delivery_digest}"
    normalized["_synccore_event_key"] = event_key

    existing = await session.scalar(select(IntegrationEvent).where(
        IntegrationEvent.event_key == event_key,
    ))
    if existing is not None:
        if (
            existing.connection_id != connection.id
            or existing.event_type != envelope.event_type
            or existing.external_record_id != envelope.external_record_id
            or existing.source_version != envelope.source_version
            or (existing.payload or {}).get("payload") != normalized["payload"]
        ):
            raise HTTPException(status_code=409, detail="WooCommerce delivery identity conflicts with an existing event.")
        return {
            "accepted": True,
            "duplicate": True,
            "event_record_id": str(existing.id),
            "event_key": existing.event_key,
            "status": existing.status,
        }

    row = IntegrationEvent(
        event_key=event_key,
        event_type=envelope.event_type,
        source="woocommerce",
        entity_id=envelope.external_record_id,
        payload=normalized,
        status="queued",
        workspace_id=connection.workspace_id,
        connection_id=connection.id,
        provider="woocommerce",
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
    try:
        await session.commit()
        await session.refresh(row)
    except IntegrityError:
        await session.rollback()
        duplicate = await session.scalar(select(IntegrationEvent).where(
            IntegrationEvent.event_key == event_key,
        ))
        if duplicate is not None:
            if (
                duplicate.connection_id == connection.id
                and duplicate.event_type == envelope.event_type
                and duplicate.external_record_id == envelope.external_record_id
                and duplicate.source_version == envelope.source_version
                and (duplicate.payload or {}).get("payload") == normalized["payload"]
            ):
                return {
                    "accepted": True,
                    "duplicate": True,
                    "event_record_id": str(duplicate.id),
                    "event_key": duplicate.event_key,
                    "status": duplicate.status,
                }
            raise HTTPException(
                status_code=409,
                detail="WooCommerce delivery identity conflicts with an existing event.",
            ) from None
        raise HTTPException(
            status_code=503,
            detail="WooCommerce webhook could not be durably queued; retry the same delivery.",
        ) from None

    return {
        "accepted": True,
        "duplicate": False,
        "delivery": "durably_queued_for_publish",
        "event_record_id": str(row.id),
        "event_key": row.event_key,
        "idempotency_key": row.idempotency_key,
        "route": event_kind(normalized),
        "entity_type": row.entity_type,
        "status": row.status,
    }