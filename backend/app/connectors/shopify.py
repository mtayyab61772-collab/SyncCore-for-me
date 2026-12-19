[Reading 435 lines from start (total: 435 lines, 0 remaining)]

import asyncio
import re
import time
from typing import Any

import httpx

from app.config import Settings


class ShopifyAPIError(RuntimeError):
    """Safe-to-display Shopify API error; never includes credentials."""


class ShopifyConnector:
    """Server-side Shopify Admin GraphQL connector using the official client-credentials grant.

    The grant is only supported for an app owned by the organization and installed
    on a store owned by that organization. Tokens live for 24 hours and are cached
    in memory with a small expiry buffer.
    """

    def __init__(self, settings: Settings):
        self.settings = settings
        self._access_token: str | None = None
        self._token_expires_at = 0.0
        self._token_lock = asyncio.Lock()

    @property
    def graphql_url(self) -> str:
        if not self.settings.shopify_shop_domain:
            raise ShopifyAPIError("SHOPIFY_SHOP_DOMAIN is not configured.")
        return (
            f"https://{self.settings.shopify_shop_domain}"
            f"/admin/api/{self.settings.shopify_api_version}/graphql.json"
        )

    async def _get_access_token(self) -> str:
        if not self.settings.shopify_is_configured:
            raise ShopifyAPIError("Shopify credentials are not fully configured.")

        if self._access_token and time.monotonic() < self._token_expires_at:
            return self._access_token

        async with self._token_lock:
            if self._access_token and time.monotonic() < self._token_expires_at:
                return self._access_token

            token_url = (
                f"https://{self.settings.shopify_shop_domain}/admin/oauth/access_token"
            )
            data = {
                "grant_type": "client_credentials",
                "client_id": self.settings.shopify_client_id,
                "client_secret": self.settings.shopify_client_secret,
            }

            try:
                async with httpx.AsyncClient(
                    timeout=self.settings.request_timeout_seconds
                ) as client:
                    response = await client.post(
                        token_url,
                        data=data,
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                    )
            except httpx.HTTPError as exc:
                raise ShopifyAPIError(
                    f"Could not reach Shopify token endpoint ({type(exc).__name__})."
                ) from None

            if response.is_error:
                # Do not include request data or response headers in the exception.
                detail = "Shopify rejected the client-credentials request."
                try:
                    payload = response.json()
                    if isinstance(payload, dict):
                        error_code = payload.get("error")
                        if isinstance(error_code, str):
                            detail += f" Error: {error_code[:160]}"
                except ValueError:
                    # Shopify sometimes returns an HTML error page for OAuth errors.
                    title = re.search(r"<title>\s*([^<]{1,180})\s*</title>", response.text, re.IGNORECASE)
                    if title:
                        detail += f" Error: {title.group(1).strip()}"
                raise ShopifyAPIError(f"{detail} HTTP {response.status_code}.")

            try:
                payload = response.json()
                token = payload["access_token"]
                expires_in = int(payload.get("expires_in", 86400))
            except (ValueError, KeyError, TypeError):
                raise ShopifyAPIError("Shopify returned an unexpected token response.") from None

            if not isinstance(token, str) or not token:
                raise ShopifyAPIError("Shopify returned an empty access token.")

            self._access_token = token
            self._token_expires_at = time.monotonic() + max(60, expires_in - 300)
            return token

    async def graphql(
        self, query: str, variables: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        token = await self._get_access_token()
        try:
            async with httpx.AsyncClient(
                timeout=self.settings.request_timeout_seconds
            ) as client:
                response = await client.post(
                    self.graphql_url,
                    json={"query": query, "variables": variables or {}},
                    headers={
                        "X-Shopify-Access-Token": token,
                        "Content-Type": "application/json",
                    },
                )
        except httpx.HTTPError as exc:
            raise ShopifyAPIError(
                f"Shopify GraphQL request failed ({type(exc).__name__})."
            ) from None

        if response.is_error:
            raise ShopifyAPIError(f"Shopify GraphQL returned HTTP {response.status_code}.")

        try:
            payload = response.json()
        except ValueError:
            raise ShopifyAPIError("Shopify returned an invalid JSON response.") from None

        errors = payload.get("errors")
        if errors:
            messages = [
                str(item.get("message", "GraphQL error"))[:180]
                for item in errors[:3]
                if isinstance(item, dict)
            ]
            raise ShopifyAPIError("Shopify GraphQL error: " + "; ".join(messages))

        data = payload.get("data")
        if not isinstance(data, dict):
            raise ShopifyAPIError("Shopify response did not contain GraphQL data.")
        return data

    async def get_shop_and_scopes(self) -> dict[str, Any]:
        query = """
        query SyncCoreShopStatus {
          shop {
            id
            name
            myshopifyDomain
            primaryDomain { url }
          }
          currentAppInstallation {
            accessScopes {
              handle
              description
            }
          }
        }
        """
        data = await self.graphql(query)
        shop = data.get("shop") or {}
        installation = data.get("currentAppInstallation") or {}
        scopes = installation.get("accessScopes") or []
        return {
            "shop": {
                "id": shop.get("id"),
                "name": shop.get("name"),
                "domain": shop.get("myshopifyDomain"),
                "primary_domain": (shop.get("primaryDomain") or {}).get("url"),
            },
            "granted_scopes": [scope.get("handle") for scope in scopes if scope.get("handle")],
        }

    async def get_products(
        self, first: int = 25, after: str | None = None
    ) -> dict[str, Any]:
        first = max(1, min(first, 100))
        query = """
        query SyncCoreProducts($first: Int!, $after: String) {
          products(first: $first, after: $after, sortKey: TITLE) {
            edges {
              cursor
              node {
                id
                title
                handle
                status
                vendor
                updatedAt
                variants(first: 250) {
                  edges {
                    node {
                      id
                      title
                      sku
                      price
                    }
                  }
                  pageInfo { hasNextPage }
                }
              }
            }
            pageInfo { hasNextPage endCursor }
          }
        }
        """
        data = await self.graphql(query, {"first": first, "after": after})
        connection = data.get("products") or {}
        records = []
        for edge in connection.get("edges") or []:
            product = edge.get("node") or {}
            variants = [
                variant_edge.get("node") or {}
                for variant_edge in (product.get("variants") or {}).get("edges") or []
            ]
            records.append(
                {
                    "external_id": product.get("id"),
                    "title": product.get("title"),
                    "handle": product.get("handle"),
                    "status": product.get("status"),
                    "vendor": product.get("vendor"),
                    "total_inventory": product.get("totalInventory"),
                    "updated_at": product.get("updatedAt"),
                    "variants": variants,
                    "variants_has_next_page": bool(
                        ((product.get("variants") or {}).get("pageInfo") or {}).get("hasNextPage")
                    ),
                }
            )
        page_info = connection.get("pageInfo") or {}
        return {
            "items": records,
            "count": len(records),
            "has_next_page": page_info.get("hasNextPage", False),
            "end_cursor": page_info.get("endCursor"),
        }

    async def get_all_products(
        self, *, page_size: int = 100, max_products: int = 1000
    ) -> dict[str, Any]:
        """Read products across cursor pages with a hard safety cap."""
        page_size = max(1, min(page_size, 100))
        max_products = max(1, min(max_products, 5000))
        items: list[dict[str, Any]] = []
        cursor: str | None = None
        has_next_page = False

        while len(items) < max_products:
            page = await self.get_products(
                first=min(page_size, max_products - len(items)),
                after=cursor,
            )
            items.extend(page.get("items") or [])
            has_next_page = bool(page.get("has_next_page"))
            next_cursor = page.get("end_cursor")
            if not has_next_page or not next_cursor:
                has_next_page = False
                break
            if next_cursor == cursor:
                raise ShopifyAPIError("Shopify product pagination returned a repeated cursor.")
            cursor = next_cursor

        return {
            "items": items,
            "count": len(items),
            "has_next_page": has_next_page,
            "end_cursor": cursor,
        }

    async def get_inventory_levels(self, first: int = 25) -> dict[str, Any]:
        first = max(1, min(first, 100))
        query = """
        query SyncCoreInventory($first: Int!) {
          locations(first: $first) {
            edges {
              node {
                id
                name
                isActive
                inventoryLevels(first: 100) {
                  edges {
                    node {
                      id
                      quantities(names: ["available", "committed", "on_hand"]) {
                        name
                        quantity
                      }
                      item {
                        id
                        sku
                        variant { id }
                      }
                    }
                  }
                  pageInfo { hasNextPage endCursor }
                }
              }
            }
            pageInfo { hasNextPage endCursor }
          }
        }
        """
        data = await self.graphql(query, {"first": first})
        locations = []
        for edge in (data.get("locations") or {}).get("edges") or []:
            location = edge.get("node") or {}
            levels = []
            for level_edge in (location.get("inventoryLevels") or {}).get("edges") or []:
                level = level_edge.get("node") or {}
                quantities = {
                    item.get("name"): item.get("quantity")
                    for item in level.get("quantities") or []
                }
                inventory_item = level.get("item") or {}
                variant = inventory_item.get("variant") or {}
                levels.append(
                    {
                        "inventory_item_id": inventory_item.get("id"),
                        "variant_id": variant.get("id"),
                        "sku": inventory_item.get("sku"),
                        "available": quantities.get("available"),
                        "committed": quantities.get("committed"),
                        "on_hand": quantities.get("on_hand"),
                    }
                )
            level_page_info = (location.get("inventoryLevels") or {}).get("pageInfo") or {}
            locations.append(
                {
                    "id": location.get("id"),
                    "name": location.get("name"),
                    "is_active": location.get("isActive"),
                    "inventory_levels": levels,
                    "inventory_levels_truncated": bool(level_page_info.get("hasNextPage")),
                    "inventory_levels_end_cursor": level_page_info.get("endCursor"),
                }
            )
        location_page_info = (data.get("locations") or {}).get("pageInfo") or {}
        truncated_locations = bool(location_page_info.get("hasNextPage"))
        truncated_levels = any(location.get("inventory_levels_truncated") for location in locations)
        return {
            "locations": locations,
            "count": len(locations),
            "locations_truncated": truncated_locations,
            "locations_end_cursor": location_page_info.get("endCursor"),
            "inventory_levels_truncated": truncated_levels,
            "truncated": truncated_locations or truncated_levels,
        }

    async def get_recent_orders(self, first: int = 20) -> dict[str, Any]:
        """Read recent orders with stable IDs and complete line-item identity for mapping."""
        first = max(1, min(first, 100))
        query = """
        query SyncCoreOrders($first: Int!) {
          orders(first: $first, sortKey: CREATED_AT, reverse: true) {
            edges {
              node {
                id
                name
                createdAt
                displayFinancialStatus
                displayFulfillmentStatus
                currencyCode
                totalPriceSet { shopMoney { amount currencyCode } }
                customer { id displayName email }
                lineItems(first: 100) {
                  edges {
                    node {
                      id
                      title
                      quantity
                      sku
                      variant { id }
                      originalUnitPriceSet { shopMoney { amount currencyCode } }
                    }
                  }
                  pageInfo { hasNextPage }
                }
              }
            }
            pageInfo { hasNextPage endCursor }
          }
        }
        """
        data = await self.graphql(query, {"first": first})
        connection = data.get("orders") or {}
        records = []
        for edge in connection.get("edges") or []:
            order = edge.get("node") or {}
            money = ((order.get("totalPriceSet") or {}).get("shopMoney") or {})
            customer = order.get("customer") or {}
            line_connection = order.get("lineItems") or {}
            line_items = []
            for item_edge in line_connection.get("edges") or []:
                item = item_edge.get("node") or {}
                variant = item.get("variant") or {}
                unit_money = ((item.get("originalUnitPriceSet") or {}).get("shopMoney") or {})
                line_items.append({
                    "external_line_id": item.get("id"),
                    "title": item.get("title"),
                    "quantity": item.get("quantity"),
                    "sku": item.get("sku"),
                    "variant_id": variant.get("id"),
                    "unit_price": unit_money.get("amount"),
                    "currency": unit_money.get("currencyCode"),
                })
            records.append({
                "external_id": order.get("id"),
                "name": order.get("name"),
                "created_at": order.get("createdAt"),
                "financial_status": order.get("displayFinancialStatus"),
                "fulfillment_status": order.get("displayFulfillmentStatus"),
                "total": money.get("amount"),
                "currency": money.get("currencyCode") or order.get("currencyCode"),
                "customer": {
                    "external_id": customer.get("id"),
                    "name": customer.get("displayName"),
                    "email": customer.get("email"),
                } if customer else None,
                "line_items": line_items,
                "line_items_truncated": bool((line_connection.get("pageInfo") or {}).get("hasNextPage")),
            })
        page_info = connection.get("pageInfo") or {}
        return {
            "items": records,
            "count": len(records),
            "has_next_page": page_info.get("hasNextPage", False),
            "end_cursor": page_info.get("endCursor"),
        }

    async def get_product_for_update(self, product_id: str) -> dict[str, Any]:
        """Read the current product fields used by the guarded write adapter."""
        query = """
        query SyncCoreProductWritePreflight($id: ID!) {
          node(id: $id) {
            ... on Product {
              id
              title
              vendor
              descriptionHtml
              updatedAt
            }
          }
        }
        """
        data = await self.graphql(query, {"id": product_id})
        product = data.get("node")
        if not isinstance(product, dict) or product.get("id") != product_id:
            raise ShopifyAPIError("Shopify product identity could not be verified.")
        return product

    async def update_product_fields(
        self, product_id: str, fields: dict[str, str]
    ) -> dict[str, Any]:
        """Update only approved product-level fields through productUpdate.

        Variant SKU/price and inventory are intentionally excluded from this
        adapter and require separate, independently reviewed capabilities.
        """
        if not isinstance(product_id, str) or not re.fullmatch(
            r"gid://shopify/Product/[0-9]+", product_id
        ):
            raise ShopifyAPIError("A valid Shopify Product GID is required.")
        if not isinstance(fields, dict) or not fields:
            raise ShopifyAPIError("At least one supported product field is required.")
        allowed = {"title", "vendor", "descriptionHtml"}
        if set(fields) - allowed:
            raise ShopifyAPIError("The Shopify product write contains unsupported fields.")
        if any(not isinstance(value, str) or not value.strip() for value in fields.values()):
            raise ShopifyAPIError("Shopify product fields must contain non-empty text values.")

        mutation = """
        mutation SyncCoreProductUpdate($identifier: ProductUpdateIdentifiers!, $product: ProductUpdateInput!) {
          productUpdate(identifier: $identifier, product: $product) {
            product { id title vendor descriptionHtml updatedAt }
            userErrors { field message }
          }
        }
        """
        data = await self.graphql(mutation, {
            "identifier": {"id": product_id},
            "product": fields,
        })
        result = data.get("productUpdate") or {}
        user_errors = result.get("userErrors") or []
        if user_errors:
            # Avoid echoing arbitrary provider response content into logs/API errors.
            fields_with_errors = [
                ".".join(item.get("field") or [])[:120]
                for item in user_errors[:5] if isinstance(item, dict)
            ]
            detail = ", ".join(item for item in fields_with_errors if item) or "provider validation"
            raise ShopifyAPIError(f"Shopify rejected the product update ({detail}).")
        product = result.get("product")
        if not isinstance(product, dict) or product.get("id") != product_id:
            raise ShopifyAPIError("Shopify did not confirm the updated product identity.")
        return {
            "id": product.get("id"), "title": product.get("title"),
            "vendor": product.get("vendor"),
            "description_html": product.get("descriptionHtml"),
            "updated_at": product.get("updatedAt"),
        }

    def clear_token_cache(self) -> None:
        self._access_token = None
        self._token_expires_at = 0.0
