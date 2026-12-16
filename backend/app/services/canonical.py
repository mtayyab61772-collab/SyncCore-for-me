[Reading 126 lines from start (total: 126 lines, 0 remaining)]

import re
from decimal import Decimal, InvalidOperation
from typing import Any


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def shopify_variant_fallback_code(external_variant_id: Any) -> str | None:
    """Build a deterministic, platform-neutral identifier for a Shopify variant."""
    if not external_variant_id:
        return None
    raw = str(external_variant_id).strip()
    numeric = raw.rsplit("/", 1)[-1] if raw.startswith("gid://") else raw
    if not numeric or not re.fullmatch(r"[A-Za-z0-9_-]+", numeric):
        return None
    return f"SHOPIFY-{numeric}"[:140]


def normalize_shopify_product(product: dict[str, Any]) -> dict[str, Any]:
    """Normalize a Shopify product into SyncCore's platform-neutral product shape."""
    variants = product.get("variants") or []
    normalized_variants: list[dict[str, Any]] = []
    issues: list[dict[str, str]] = []

    raw_status = _clean_text(product.get("status"))
    status = (raw_status or "UNKNOWN").upper()
    if raw_status and status != "ACTIVE":
        issues.append({
            "code": "NON_ACTIVE_PRODUCT",
            "message": f"Product status is {status}; draft and archived products are excluded from synchronization.",
        })

    if product.get("variants_has_next_page"):
        issues.append({
            "code": "VARIANT_LIMIT_EXCEEDED",
            "message": "Product has more than 250 variants; remaining variants were not imported.",
        })

    for variant in variants:
        sku = _clean_text(variant.get("sku"))
        variant_id = variant.get("id") or variant.get("external_variant_id")
        external_key = sku or shopify_variant_fallback_code(variant_id)
        raw_price = _clean_text(variant.get("price"))
        price = None
        if raw_price is not None:
            try:
                price = str(Decimal(raw_price).quantize(Decimal("0.01")))
            except InvalidOperation:
                issues.append({"code": "INVALID_PRICE", "message": "Variant price is not a valid decimal."})
        if not sku and not external_key:
            issues.append({
                "code": "MISSING_SKU_AND_VARIANT_ID",
                "message": "Variant has no SKU and no usable Shopify variant ID for a stable identifier.",
            })
        normalized_variants.append({
            "external_variant_id": variant_id,
            "external_inventory_item_id": (variant.get("inventoryItem") or {}).get("id"),
            "sku": sku,
            "external_key": external_key,
            "key_source": "sku" if sku else ("shopify_variant_id" if external_key else None),
            "variant_title": _clean_text(variant.get("title")),
            "price": price,
            "inventory_quantity": variant.get("inventoryQuantity"),
        })

    return {
        "source_system": "shopify",
        "source_record_id": product.get("external_id"),
        "canonical_key": None,
        "title": _clean_text(product.get("title")),
        "handle": _clean_text(product.get("handle")),
        "vendor": _clean_text(product.get("vendor")),
        "status": status,
        "updated_at": product.get("updated_at"),
        "variants": normalized_variants,
        "issues": issues,
    }


def build_shopify_product_preview(products: list[dict[str, Any]]) -> dict[str, Any]:
    """Create a platform-neutral, no-write product mapping preview."""
    normalized = [normalize_shopify_product(item) for item in products]
    occurrences: dict[str, int] = {}
    for product in normalized:
        for variant in product["variants"]:
            key = variant.get("external_key")
            if key:
                occurrences[key] = occurrences.get(key, 0) + 1

    for product in normalized:
        for variant in product["variants"]:
            key = variant.get("external_key")
            if key and occurrences.get(key, 0) > 1:
                product["issues"].append({
                    "code": "DUPLICATE_SKU" if variant.get("key_source") == "sku" else "DUPLICATE_EXTERNAL_KEY",
                    "message": "The proposed external product key occurs more than once in the Shopify catalogue.",
                })

    ready = 0
    needs_review = 0
    for product in normalized:
        product["mapping_status"] = "ready" if not product["issues"] else "needs_review"
        if product["mapping_status"] == "ready":
            ready += 1
        else:
            needs_review += 1

    return {
        "source": "Shopify Admin GraphQL API",
        "target": "SAP S/4HANA Cloud",
        "mode": "read_only_preview",
        "writes_performed": 0,
        "writes_supported": False,
        "summary": {
            "products_reviewed": len(normalized),
            "ready_for_mapping": ready,
            "needs_review": needs_review,
        },
        "items": normalized,
        "notice": "Read-only preview. No records were created or modified in Shopify or SAP.",
    }
