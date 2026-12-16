[Reading 98 lines from start (total: 98 lines, 0 remaining)]

import json
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db_session
from app.models import IntegrationEvent
from app.services.event_bus import publish_event
from app.services.shopify_webhooks import verify_shopify_signature

router = APIRouter()
settings = get_settings()

TOPIC_TYPES = {
    "products/create": "product.webhook",
    "products/update": "product.webhook",
    "inventory_levels/update": "inventory.webhook",
    "orders/create": "order.webhook",
    "orders/updated": "order.webhook",
    "orders/cancelled": "order.webhook",
    "refunds/create": "order.refund",
    "fulfillments/create": "fulfillment.webhook",
    "fulfillments/update": "fulfillment.webhook",
}


@router.post("/api/v1/webhooks/shopify/events", status_code=202)
async def receive_shopify_event(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    hmac_header: str | None = Header(default=None, alias="X-Shopify-Hmac-Sha256"),
    webhook_id: str | None = Header(default=None, alias="X-Shopify-Webhook-Id"),
    topic: str | None = Header(default=None, alias="X-Shopify-Topic"),
    shop_domain: str | None = Header(default=None, alias="X-Shopify-Shop-Domain"),
):
    raw_body = await request.body()
    if not verify_shopify_signature(raw_body, hmac_header):
        raise HTTPException(status_code=401, detail="Invalid Shopify webhook signature.")
    if not webhook_id or not topic or not shop_domain:
        raise HTTPException(status_code=400, detail="Required Shopify webhook headers are missing.")
    normalized_topic = topic.lower().strip()
    event_type = TOPIC_TYPES.get(normalized_topic)
    if not event_type:
        raise HTTPException(status_code=400, detail="Unsupported Shopify webhook topic.")
    if settings.shopify_shop_domain and shop_domain.lower() != settings.shopify_shop_domain.lower():
        raise HTTPException(status_code=403, detail="Webhook shop domain does not match the configured store.")
    try:
        payload: Any = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Webhook body is not valid JSON.") from None
    if not isinstance(payload, dict) or not payload.get("id"):
        raise HTTPException(status_code=400, detail="Webhook payload does not contain its resource ID.")

    event_key = f"shopify:{webhook_id[:230]}"
    envelope = {
        "event_id": event_key,
        "event_type": event_type,
        "source": "shopify",
        "entity_id": str(payload["id"]),
        "topic": normalized_topic,
        "shop_domain": shop_domain.lower(),
        "payload": payload,
    }
    row = await session.scalar(select(IntegrationEvent).where(IntegrationEvent.event_key == event_key))
    if row is None:
        row = IntegrationEvent(
            event_key=event_key, event_type=event_type, source="shopify",
            entity_id=str(payload["id"]), payload=envelope, status="queued",
        )
        session.add(row)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            row = await session.scalar(select(IntegrationEvent).where(IntegrationEvent.event_key == event_key))
            if row is None:
                raise HTTPException(status_code=503, detail="Webhook was received but its event record could not be recovered.")
            if row.status != "publish_failed":
                return {"accepted": True, "duplicate": True, "event_id": event_key}
    elif row.status != "publish_failed":
        return {"accepted": True, "duplicate": True, "event_id": event_key}

    try:
        row.status = "queued"
        row.last_error = None
        await session.commit()
        await publish_event(envelope)
    except Exception as exc:
        row.status = "publish_failed"
        row.last_error = str(exc)[:1000]
        await session.commit()
        raise HTTPException(status_code=503, detail="Webhook is safely recorded, but queue publishing failed; Shopify may retry.") from exc

    return {"accepted": True, "duplicate": False, "event_id": event_key}
