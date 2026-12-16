[Reading 133 lines from start (total: 133 lines, 0 remaining)]

"""Temporarily filter SyncCore's product webhooks to one test product.

Default mode is read-only. Use --apply --product-id <numeric Shopify ID>
to isolate both product topics, then --apply --clear after the test.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from app.config import get_settings  # noqa: E402
from app.connectors.shopify import ShopifyAPIError, ShopifyConnector  # noqa: E402

WEBHOOK_URL = (
    "https://radiance-ensnare-king.ngrok-free.dev/api/v1/webhooks/shopify/events"
)
TOPICS = {"PRODUCTS_CREATE", "PRODUCTS_UPDATE"}
LIST_QUERY = """
query SyncCoreWebhookSubscriptions($first: Int!, $after: String) {
  webhookSubscriptions(first: $first, after: $after) {
    edges { node { id topic uri filter } }
    pageInfo { hasNextPage endCursor }
  }
}
"""
UPDATE_MUTATION = """
mutation SyncCoreUpdateWebhookFilter(
  $id: ID!,
  $webhookSubscription: WebhookSubscriptionInput!
) {
  webhookSubscriptionUpdate(
    id: $id,
    webhookSubscription: $webhookSubscription
  ) {
    webhookSubscription { id topic uri filter }
    userErrors { field message }
  }
}
"""


async def list_subscriptions(client: ShopifyConnector) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        data = await client.graphql(LIST_QUERY, {"first": 50, "after": cursor})
        connection = data.get("webhookSubscriptions") or {}
        result.extend(edge.get("node") or {} for edge in connection.get("edges") or [])
        page = connection.get("pageInfo") or {}
        if not page.get("hasNextPage"):
            return result
        next_cursor = page.get("endCursor")
        if not next_cursor or next_cursor == cursor:
            raise RuntimeError("Invalid Shopify webhook pagination cursor.")
        cursor = next_cursor


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product-id")
    parser.add_argument("--clear", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    if args.clear and args.product_id:
        parser.error("Use either --clear or --product-id, not both.")
    if not args.clear and not args.product_id:
        parser.error("Supply --product-id or --clear.")
    if args.product_id and not args.product_id.isdigit():
        parser.error("--product-id must be the numeric Shopify product ID.")

    desired_filter = None if args.clear else f"id:{args.product_id} AND status:active"
    client = ShopifyConnector(get_settings())
    try:
        subscriptions = await list_subscriptions(client)
        selected = [
            item for item in subscriptions
            if item.get("topic") in TOPICS and item.get("uri") == WEBHOOK_URL
        ]
        found = {item.get("topic") for item in selected}
        if found != TOPICS:
            raise RuntimeError(
                "Could not find both SyncCore product subscriptions at the expected HTTPS endpoint."
            )

        for item in selected:
            print(f"{item['topic']}_CURRENT_FILTER={item.get('filter') or '(none)'}")
            print(f"{item['topic']}_TARGET_FILTER={desired_filter or '(none)'}")
        if not args.apply:
            print("DRY_RUN=ready; no Shopify subscription was changed.")
            return 0

        for item in selected:
            result = await client.graphql(
                UPDATE_MUTATION,
                {
                    "id": item["id"],
                    "webhookSubscription": {"filter": desired_filter},
                },
            )
            payload = result.get("webhookSubscriptionUpdate") or {}
            errors = payload.get("userErrors") or []
            if errors:
                details = "; ".join(str(error.get("message") or "Unknown error") for error in errors)
                raise RuntimeError(f"Shopify rejected filter update: {details}")
            updated = payload.get("webhookSubscription") or {}
            if updated.get("id") != item["id"] or updated.get("filter") != desired_filter:
                raise RuntimeError(f"Shopify did not confirm filter update for {item['topic']}.")
            print(f"{item['topic']}_UPDATED=yes")

        verified = await list_subscriptions(client)
        for topic in TOPICS:
            current = next(
                (item for item in verified if item.get("topic") == topic and item.get("uri") == WEBHOOK_URL),
                None,
            )
            if current is None or current.get("filter") != desired_filter:
                raise RuntimeError(f"Post-update verification failed for {topic}.")
        print("FILTER_POST_UPDATE_VERIFICATION=passed")
        return 0
    except (ShopifyAPIError, RuntimeError) as exc:
        print(f"FILTER_UPDATE_FAILED={exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
