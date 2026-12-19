"""Guarded Shopify product write adapter.

This adapter is intentionally not wired into the Phase 5.5 execution endpoint.
The operator kill switch defaults to false and the endpoint continues to fail
closed until a separately reviewed activation milestone.
"""
from __future__ import annotations

from typing import Any

from app.config import Settings
from app.connectors.shopify import ShopifyAPIError, ShopifyConnector


SHOPIFY_PRODUCT_UPDATE_FIELDS = {"title", "vendor", "descriptionHtml"}


class ShopifyWriteBlocked(RuntimeError):
    """A Shopify write failed a local safety precondition."""


def build_shopify_product_update_fields(staging_payload: dict[str, Any]) -> dict[str, str]:
    """Translate only the supported product-level subset of the staging contract."""
    if not isinstance(staging_payload, dict) or not staging_payload:
        raise ShopifyWriteBlocked("A non-empty staging payload is required.")
    unsupported = set(staging_payload) - SHOPIFY_PRODUCT_UPDATE_FIELDS
    if unsupported:
        raise ShopifyWriteBlocked(
            "This adapter does not support variant, inventory, or unknown product fields."
        )
    fields: dict[str, str] = {}
    for key, value in staging_payload.items():
        if not isinstance(value, str) or not value.strip():
            raise ShopifyWriteBlocked("Shopify product update values must be non-empty text.")
        fields[key] = value
    return fields


class ShopifyProductWriteAdapter:
    """Single-product, product-level update adapter with a default-off kill switch."""

    def __init__(self, connector: ShopifyConnector, settings: Settings):
        self.connector = connector
        self.settings = settings

    async def update_product(
        self, *, product_id: str, staging_payload: dict[str, Any],
        expected_updated_at: str,
    ) -> dict[str, Any]:
        if not self.settings.shopify_write_enabled:
            raise ShopifyWriteBlocked("Shopify writes are disabled by SHOPIFY_WRITE_ENABLED.")
        if not isinstance(expected_updated_at, str) or not expected_updated_at.strip():
            raise ShopifyWriteBlocked("A previously observed Shopify updatedAt value is required.")
        fields = build_shopify_product_update_fields(staging_payload)

        identity = await self.connector.get_shop_and_scopes()
        scopes = set(identity.get("granted_scopes") or [])
        if "write_products" not in scopes:
            raise ShopifyWriteBlocked("The Shopify app is missing the required write_products scope.")

        current = await self.connector.get_product_for_update(product_id)
        if current.get("updatedAt") != expected_updated_at:
            raise ShopifyWriteBlocked("Shopify product changed after the approved snapshot; a new safety check is required.")

        try:
            updated = await self.connector.update_product_fields(product_id, fields)
        except ShopifyAPIError:
            raise
        if updated.get("id") != product_id:
            raise ShopifyWriteBlocked("Shopify did not confirm the expected product identity.")
        # A successful mutation response is not sufficient evidence of persisted
        # state. Read the product back and compare only the fields this attempt changed.
        try:
            observed = await self.connector.get_product_for_update(product_id)
        except ShopifyAPIError:
            return {
                "provider": "shopify", "entity_type": "product",
                "status": "reconciliation_required",
                "reason_code": "POST_WRITE_READBACK_FAILED",
                "product_id": product_id, "updated_at": updated.get("updated_at"),
                "updated_fields": sorted(fields), "mismatched_fields": [],
                "provider_write_performed": True,
                "message": "Shopify accepted the update, but SyncCore could not verify the persisted product state.",
            }

        mismatched = sorted(
            key for key, expected in fields.items()
            if observed.get(key) != expected
        )
        if mismatched:
            return {
                "provider": "shopify", "entity_type": "product",
                "status": "reconciliation_required",
                "reason_code": "POST_WRITE_VALUE_MISMATCH",
                "product_id": product_id, "updated_at": observed.get("updatedAt"),
                "updated_fields": sorted(fields), "mismatched_fields": mismatched,
                "provider_write_performed": True,
                "message": "Shopify returned an update response, but read-back values do not match the approved payload.",
            }
        return {
            "provider": "shopify", "entity_type": "product",
            "status": "succeeded", "product_id": product_id,
            "updated_at": observed.get("updatedAt") or updated.get("updated_at"),
            "updated_fields": sorted(fields), "mismatched_fields": [],
            "provider_write_performed": True,
            "reconciliation_status": "verified",
        }