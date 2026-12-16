[Reading 34 lines from start (total: 34 lines, 0 remaining)]

import asyncio
import base64
import hashlib
import hmac
import json
import uuid
import httpx

from app.config import get_settings


async def main():
    settings = get_settings()
    body = json.dumps({"id": 9911223344, "title": "SyncCore Phase 1 synthetic webhook"}).encode()
    signature = base64.b64encode(
        hmac.new(settings.shopify_client_secret.encode(), body, hashlib.sha256).digest()
    ).decode()
    webhook_id = "phase1-" + str(uuid.uuid4())
    headers = {
        "X-Shopify-Hmac-Sha256": signature,
        "X-Shopify-Webhook-Id": webhook_id,
        "X-Shopify-Topic": "products/update",
        "X-Shopify-Shop-Domain": settings.shopify_shop_domain,
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient() as client:
        first = await client.post("http://127.0.0.1:8000/api/v1/webhooks/shopify/events", content=body, headers=headers)
        second = await client.post("http://127.0.0.1:8000/api/v1/webhooks/shopify/events", content=body, headers=headers)
        print("first_delivery", first.status_code, first.json())
        print("duplicate_delivery", second.status_code, second.json())


if __name__ == "__main__":
    asyncio.run(main())
