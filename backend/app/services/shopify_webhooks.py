[Reading 114 lines from start (total: 114 lines, 0 remaining)]

﻿import asyncio
import base64
import hashlib
import hmac
import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db_session
from app.models import ShopifyWebhookEvent

router = APIRouter()
settings = get_settings()


def verify_shopify_signature(raw_body: bytes, supplied: str | None) -> bool:
    secret = settings.shopify_client_secret
    if not secret or not supplied:
        return False
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, supplied.strip())


@router.post("/api/v1/webhooks/shopify/products", status_code=202)
async def receive_shopify_product_webhook(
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
    if topic.lower() not in {"products/create", "products/update"}:
        raise HTTPException(status_code=400, detail="Unsupported Shopify webhook topic.")
    if settings.shopify_shop_domain and shop_domain.lower() != settings.shopify_shop_domain.lower():
        raise HTTPException(status_code=403, detail="Webhook shop domain does not match the configured store.")
    try:
        payload = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Webhook body is not valid JSON.") from None
    if not isinstance(payload, dict) or not payload.get("id"):
        raise HTTPException(status_code=400, detail="Webhook payload does not contain a product ID.")

    event = ShopifyWebhookEvent(
        webhook_id=webhook_id[:255],
        topic=topic.lower(),
        shop_domain=shop_domain.lower()[:255],
        payload=payload,
        status="queued",
        attempts=0,
        available_at=datetime.now(timezone.utc),
    )
    session.add(event)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        return {"accepted": True, "duplicate": True, "webhook_id": webhook_id}
    return {"accepted": True, "duplicate": False, "webhook_id": webhook_id}


async def process_queued_webhooks_once() -> int:
    """Persist Shopify product deliveries as awaiting SAP write enablement.

    No business-record writes are attempted because the configured SAP sandbox
    is read-only. The original webhook payload remains available for a later
    authorized, customer-specific SAP integration release.
    """
    from app.database import session_factory

    if session_factory is None:
        return 0

    processed = 0
    async with session_factory() as session:
        result = await session.scalars(
            select(ShopifyWebhookEvent)
            .where(ShopifyWebhookEvent.status.in_(["queued", "retry"]))
            .order_by(ShopifyWebhookEvent.created_at.asc())
            .limit(25)
            .with_for_update(skip_locked=True)
        )
        events = result.all()
        for event in events:
            event.status = "awaiting_sap_write"
            event.last_error = "SAP sandbox is read-only. No SAP business record write was attempted."
            processed += 1
        if events:
            await session.commit()
    return processed


async def webhook_worker_loop() -> None:
    while True:
        try:
            await process_queued_webhooks_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            # Keep the API alive; durable webhook rows remain available for inspection.
            pass
        await asyncio.sleep(5)

