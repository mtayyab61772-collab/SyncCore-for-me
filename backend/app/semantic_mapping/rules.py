"""Explicit deterministic mapping rules. No fuzzy matching or AI."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator


TransformOperation = Literal[
    "trim", "normalize_whitespace", "uppercase", "lowercase",
    "to_decimal", "to_integer",
]


class MappingRule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_id: str
    provider: str
    entity_type: str = "product"
    source_path: str
    concept_id: str
    transforms: tuple[TransformOperation, ...] = ()
    value_map: dict[str, Any] | None = None
    approved: bool = False
    rejected: bool = False
    version: str = "1"
    description: str = ""

    @field_validator("provider")
    @classmethod
    def normalize_provider(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("provider cannot be empty")
        return normalized

    @field_validator("entity_type")
    @classmethod
    def normalize_entity_type(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not normalized or not normalized[0].isalpha() or not all(
            character.isalnum() or character == "_" for character in normalized
        ):
            raise ValueError("entity_type must be a normalized canonical entity key")
        return normalized

    @field_validator("source_path", "concept_id", "rule_id")
    @classmethod
    def require_non_empty_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("mapping rule identifiers and paths cannot be empty")
        return normalized

    @field_validator("source_path")
    @classmethod
    def validate_source_path(cls, value: str) -> str:
        if value.startswith(".") or value.endswith(".") or ".." in value:
            raise ValueError("source_path contains an invalid empty path segment")
        return value


DEFAULT_PRODUCT_RULES: tuple[MappingRule, ...] = (
    MappingRule(
        rule_id="netsuite-item-id-v1", provider="netsuite",
        source_path="Item ID", concept_id="product.identifier.netsuite_item_id",
        transforms=("trim",), approved=True,
        description="Preserve NetSuite's item record identifier.",
    ),
    MappingRule(
        rule_id="netsuite-display-name-v1", provider="netsuite",
        source_path="Display Name", concept_id="product.name",
        transforms=("trim", "normalize_whitespace"), approved=True,
    ),
    MappingRule(
        rule_id="netsuite-location-quantity-review-v1", provider="netsuite",
        source_path="Location Quantity", concept_id="inventory.on_hand.value",
        transforms=("to_decimal",), approved=False,
        description="Requires confirmation of quantity type, location and unit.",
    ),
    MappingRule(
        rule_id="netsuite-sales-price-review-v1", provider="netsuite",
        source_path="Sales Price", concept_id="pricing.sales.amount",
        transforms=("to_decimal",), approved=False,
        description="Requires currency, price level and effective-date context.",
    ),

    # Shopify Admin product DTOs. Identity uses the first variant's exact SKU;
    # product/variant IDs are never substituted for business identifiers.
    MappingRule(
        rule_id="shopify-product-name-v1", provider="shopify",
        source_path="title", concept_id="product.name",
        transforms=("trim", "normalize_whitespace"), approved=True,
        description="Shopify product title mapped to canonical product name.",
    ),
    MappingRule(
        rule_id="shopify-first-variant-sku-v1", provider="shopify",
        source_path="variants.0.sku", concept_id="product.sku",
        transforms=("trim",), approved=True,
        description="First Shopify variant SKU used as an exact identity candidate.",
    ),

    # WooCommerce REST product DTOs. Price values stay unmapped by default:
    # Woo price fields need currency/tax/price-list context before canonical use.
    MappingRule(
        rule_id="woocommerce-product-name-v1", provider="woocommerce",
        source_path="name", concept_id="product.name",
        transforms=("trim", "normalize_whitespace"), approved=True,
        description="WooCommerce product display name.",
    ),
    MappingRule(
        rule_id="woocommerce-product-sku-v1", provider="woocommerce",
        source_path="sku", concept_id="product.sku",
        transforms=("trim",), approved=True,
        description="WooCommerce product SKU; used only as an exact identity candidate.",
    ),
    MappingRule(
        rule_id="woocommerce-product-description-v1", provider="woocommerce",
        source_path="description", concept_id="product.description",
        transforms=("trim",), approved=True,
        description="WooCommerce product description; HTML content is treated as text for staging.",
    ),
 )


def get_default_product_rules(provider: str) -> tuple[MappingRule, ...]:
    normalized = provider.strip().lower()
    return tuple(rule for rule in DEFAULT_PRODUCT_RULES if rule.provider == normalized)
