[Reading 80 lines from start (total: 80 lines, 0 remaining)]

from app.services.canonical import build_shopify_product_preview, normalize_shopify_product


def test_normalize_shopify_product_maps_variant_fields():
    product = {
        "external_id": "gid://shopify/Product/100",
        "title": "Industrial Motor",
        "handle": "industrial-motor",
        "vendor": "NEXAFAB Demo Supply",
        "status": "ACTIVE",
        "variants": [{
            "id": "gid://shopify/ProductVariant/200",
            "sku": "MTR-100",
            "price": "250.00",
            "inventoryQuantity": 12,
            "inventoryItem": {"id": "gid://shopify/InventoryItem/300"},
        }],
    }
    mapped = normalize_shopify_product(product)
    assert mapped["source_system"] == "shopify"
    assert mapped["variants"][0]["sku"] == "MTR-100"
    assert mapped["variants"][0]["external_key"] == "MTR-100"
    assert mapped["variants"][0]["price"] == "250.00"
    assert mapped["issues"] == []


def test_normalizer_blocks_products_when_variant_connection_is_truncated():
    product = {
        "external_id": "product-with-many-variants",
        "title": "Large Variant Catalogue",
        "variants_has_next_page": True,
        "variants": [{"id": "variant-1", "sku": "LARGE-1", "price": "10.00"}],
    }
    mapped = build_shopify_product_preview([product])
    assert mapped["summary"]["ready_for_mapping"] == 0
    assert mapped["summary"]["needs_review"] == 1
    assert any(issue["code"] == "VARIANT_LIMIT_EXCEEDED" for issue in mapped["items"][0]["issues"])


def test_missing_sku_uses_deterministic_platform_neutral_external_key():
    product = {
        "external_id": "gid://shopify/Product/100",
        "title": "No SKU product",
        "status": "ACTIVE",
        "variants": [{"id": "gid://shopify/ProductVariant/200", "sku": None, "price": "12.50"}],
    }
    preview = build_shopify_product_preview([product])
    variant = preview["items"][0]["variants"][0]
    assert variant["external_key"] == "SHOPIFY-200"
    assert variant["key_source"] == "shopify_variant_id"
    assert preview["summary"]["ready_for_mapping"] == 1


def test_draft_and_archived_products_are_excluded_from_mapping():
    for status in ("DRAFT", "ARCHIVED"):
        preview = build_shopify_product_preview([{
            "external_id": "gid://shopify/Product/300",
            "title": "Inactive product",
            "status": status,
            "variants": [{"id": "gid://shopify/ProductVariant/400", "sku": "OLD-400", "price": "5.00"}],
        }])
        assert preview["summary"]["ready_for_mapping"] == 0
        assert any(issue["code"] == "NON_ACTIVE_PRODUCT" for issue in preview["items"][0]["issues"])


def test_mapping_preview_flags_missing_and_duplicate_skus_without_writes():
    products = [
        {"external_id": "product-1", "title": "Product One", "variants": [{"sku": "DUP-1", "price": "10.00"}]},
        {"external_id": "product-2", "title": "Product Two", "variants": [{"sku": "DUP-1", "price": "12.00"}, {"sku": None, "price": "4.00"}]},
    ]
    result = build_shopify_product_preview(products)
    assert result["mode"] == "read_only_preview"
    assert result["writes_performed"] == 0
    assert result["writes_supported"] is False
    assert result["summary"]["products_reviewed"] == 2
    assert result["summary"]["needs_review"] == 2
    assert any(issue["code"] == "DUPLICATE_SKU" for issue in result["items"][0]["issues"])
    fallback = result["items"][1]["variants"][1]
    assert fallback["external_key"] is None
    assert any(issue["code"] == "MISSING_SKU_AND_VARIANT_ID" for issue in result["items"][1]["issues"])
