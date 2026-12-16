[Reading 169 lines from start (total: 169 lines, 0 remaining)]

"""Safely register SyncCore's Shopify product webhooks.

Default mode is read-only. Pass --apply only after the product access scope
is granted and the public webhook endpoint has been verified.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

import httpx

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from app.config import get_settings  # noqa: E402
from app.connectors.shopify import ShopifyAPIError, ShopifyConnector  # noqa: E402

DEFAULT_WEBHOOK_URL = (
    "https://radiance-ensnare-king.ngrok-free.dev/api/v1/webhooks/shopify/events"
)
TOPICS = ("PRODUCTS_CREATE", "PRODUCTS_UPDATE")
LIST_QUERY = """
query SyncCoreWebhookSubscriptions($first: Int!, $after: String) {
  webhookSubscriptions(first: $first, after: $after) {
    edges { node { id topic uri } }
    pageInfo { hasNextPage endCursor }
  }
}
"""
CREATE_MUTATION = """
mutation SyncCoreCreateWebhook(
  $topic: WebhookSubscriptionTopic!,
  $webhookSubscription: WebhookSubscriptionInput!
) {
  webhookSubscriptionCreate(
    topic: $topic,
    webhookSubscription: $webhookSubscription
  ) {
    webhookSubscription { id topic uri }
    userErrors { field message }
  }
}
"""


async def list_subscriptions(client: ShopifyConnector) -> list[dict[str, Any]]:
    subscriptions: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        data = await client.graphql(LIST_QUERY, {"first": 50, "after": cursor})
        connection = data.get("webhookSubscriptions") or {}
        subscriptions.extend(
            edge.get("node") or {} for edge in connection.get("edges") or []
        )
        page = connection.get("pageInfo") or {}
        if not page.get("hasNextPage"):
            return subscriptions
        next_cursor = page.get("endCursor")
        if not next_cursor or next_cursor == cursor:
            raise RuntimeError("Shopify webhook pagination returned an invalid cursor.")
        cursor = next_cursor


async def verify_public_endpoint(url: str) -> None:
    status_url = url.rsplit("/", 1)[0] + "/status"
    async with httpx.AsyncClient(timeout=20, follow_redirects=True) as session:
        response = await session.get(
            status_url, headers={"ngrok-skip-browser-warning": "1"}
        )
    if response.is_error:
        raise RuntimeError(
            f"Public SyncCore webhook status endpoint returned HTTP {response.status_code}."
        )
    try:
        payload = response.json()
    except ValueError:
        raise RuntimeError("Public SyncCore webhook status endpoint did not return JSON.") from None
    if payload.get("signature_verification") != "HMAC-SHA256":
        raise RuntimeError("Public endpoint is not the expected SyncCore webhook receiver.")


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Create missing Shopify subscriptions.")
    parser.add_argument("--webhook-url", default=DEFAULT_WEBHOOK_URL)
    args = parser.parse_args()

    client = ShopifyConnector(get_settings())
    try:
        shop = await client.get_shop_and_scopes()
        domain = (shop.get("shop") or {}).get("domain")
        scopes = set(shop.get("granted_scopes") or [])
        has_products_scope = bool({"read_products", "write_products"} & scopes)
        print(f"SHOP={domain or 'unknown'}")
        print(f"WEBHOOK_ENDPOINT={args.webhook_url}")
        print(f"PRODUCTS_SCOPE={'granted' if has_products_scope else 'missing'}")
        if not has_products_scope:
            print("ACTION_REQUIRED=Grant read_products or write_products to the NEXAFAB SyncCore app.")
            return 2

        await verify_public_endpoint(args.webhook_url)
        existing = await list_subscriptions(client)
        for topic in TOPICS:
            matches = [item for item in existing if item.get("topic") == topic]
            if any(item.get("uri") == args.webhook_url for item in matches):
                print(f"{topic}=already_registered")
            elif matches:
                print(f"{topic}=conflict_existing_subscription")
                print("No subscription was changed; review the existing callback URL manually.")
                return 3
            else:
                print(f"{topic}=missing")

        missing = [
            topic for topic in TOPICS
            if not any(
                item.get("topic") == topic and item.get("uri") == args.webhook_url
                for item in existing
            )
        ]
        if not args.apply:
            print(f"DRY_RUN=ready_to_create_{len(missing)}")
            print("No Shopify settings were changed. Re-run with --apply to register missing subscriptions.")
            return 0

        for topic in missing:
            result = await client.graphql(
                CREATE_MUTATION,
                {
                    "topic": topic,
                    "webhookSubscription": {
                        "uri": args.webhook_url,
                        "format": "JSON",
                    },
                },
            )
            payload = result.get("webhookSubscriptionCreate") or {}
            errors = payload.get("userErrors") or []
            if errors:
                messages = "; ".join(
                    str(error.get("message") or "Unknown Shopify error")[:200]
                    for error in errors
                )
                raise RuntimeError(f"Shopify rejected {topic}: {messages}")
            created = payload.get("webhookSubscription") or {}
            if created.get("topic") != topic or created.get("uri") != args.webhook_url:
                raise RuntimeError(f"Shopify did not confirm the {topic} subscription.")
            print(f"{topic}=created")

        verified = await list_subscriptions(client)
        for topic in TOPICS:
            if not any(
                item.get("topic") == topic and item.get("uri") == args.webhook_url
                for item in verified
            ):
                raise RuntimeError(f"Post-create verification failed for {topic}.")
        print("POST_CREATE_VERIFICATION=passed")
        return 0
    except (ShopifyAPIError, httpx.HTTPError, RuntimeError) as exc:
        print(f"REGISTRATION_FAILED={exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
