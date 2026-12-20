"""Guarded Shopify product write adapter.

This adapter is intentionally not wired into the Phase 5.5 execution endpoint.
The operator kill switch defaults to false and the endpoint continues to fail
closed until a separately reviewed activation milestone.
"""
from __future__ import annotations

import re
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
        if not isinstance(product_id, str) or not re.fullmatch(r"gid://shopify/Product/[0-9]+", product_id):
            raise ShopifyWriteBlocked("A valid Shopify Product GID is required.")
        fields = build_shopify_product_update_fields(staging_payload)

        identity = await self.connector.get_shop_and_scopes()
        expected_domain = str(getattr(self.connector.settings, "shopify_shop_domain", "") or "").strip().lower()
        actual_domain = str(((identity.get("shop") or {}).get("domain")) or "").strip().lower()
        if not expected_domain or actual_domain != expected_domain:
            raise ShopifyWriteBlocked("The authenticated Shopify store does not match the workspace target connection.")
        scopes = set(identity.get("granted_scopes") or [])
        if "write_products" not in scopes:
            raise ShopifyWriteBlocked("The Shopify app is missing the required write_products scope.")

        current = await self.connector.get_product_for_update(product_id)
        if current.get("updatedAt") != expected_updated_at:
            raise ShopifyWriteBlocked("Shopify product changed after the approved snapshot; a new safety check is required.")

        try:
            updated = await self.connector.update_product_fields(product_id, fields)
        except ShopifyAPIError:
            # A provider/transport failure can occur after Shopify received the mutation.
            # Never auto-retry an ambiguous mutation outcome.
            return {
                "provider": "shopify", "entity_type": "product",
                "status": "reconciliation_required",
                "reason_code": "SHOPIFY_MUTATION_OUTCOME_UNKNOWN",
                "product_id": product_id, "updated_at": None,
                "updated_fields": sorted(fields), "mismatched_fields": [],
                "provider_write_performed": None,
                "message": "The Shopify mutation response was not confirmed. Reconcile the product before any retry.",
            }
        if updated.get("id") != product_id:
            return {
                "provider": "shopify", "entity_type": "product",
                "status": "reconciliation_required",
                "reason_code": "SHOPIFY_MUTATION_IDENTITY_UNCONFIRMED",
                "product_id": product_id, "updated_at": updated.get("updated_at"),
                "updated_fields": sorted(fields), "mismatched_fields": [],
                "provider_write_performed": None,
                "message": "Shopify did not confirm the expected product identity after the mutation. Reconcile before retrying.",
            }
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