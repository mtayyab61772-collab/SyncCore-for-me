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
    entity_type: Literal["product"] = "product"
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
        rule_id="sap-material-number-v1", provider="sap_s4hana",
        source_path="Material Number", concept_id="product.identifier.sap_material_number",
        transforms=("trim",), approved=True,
        description="Preserve SAP's material number as a SAP-specific identifier.",
    ),
    MappingRule(
        rule_id="sap-product-id-v1", provider="sap_s4hana",
        source_path="Product", concept_id="product.identifier.sap_product_id",
        transforms=("trim",), approved=True,
        description="Preserve the SAP API Product identifier as a SAP-specific identifier.",
    ),
    MappingRule(
        rule_id="sap-material-description-v1", provider="sap_s4hana",
        source_path="Material Description", concept_id="product.name",
        transforms=("trim", "normalize_whitespace"), approved=True,
    ),
    MappingRule(
        rule_id="sap-plant-stock-review-v1", provider="sap_s4hana",
        source_path="Plant Stock", concept_id="inventory.on_hand.value",
        transforms=("to_decimal",), approved=False,
        description="Requires verified plant, storage location, stock type and unit semantics.",
    ),
    MappingRule(
        rule_id="sap-material-price-review-v1", provider="sap_s4hana",
        source_path="Material Price", concept_id="pricing.sales.amount",
        transforms=("to_decimal",), approved=False,
        description="A material/valuation price is not automatically a sales price.",
    ),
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
    MappingRule(
        rule_id="shopify-product-id-v1", provider="shopify",
        source_path="Product ID", concept_id="product.identifier.shopify_product_id",
        transforms=("trim",), approved=True,
        description="Preserve Shopify's product ID; it is not a SKU.",
    ),
    MappingRule(
        rule_id="shopify-title-v1", provider="shopify",
        source_path="Title", concept_id="product.name",
        transforms=("trim", "normalize_whitespace"), approved=True,
    ),
    MappingRule(
        rule_id="shopify-sku-v1", provider="shopify",
        source_path="SKU", concept_id="product.sku",
        transforms=("trim",), approved=True,
    ),
    MappingRule(
        rule_id="shopify-inventory-review-v1", provider="shopify",
        source_path="Inventory", concept_id="inventory.available.value",
        transforms=("to_decimal",), approved=False,
        description="Requires the inventory API's quantity type and location context.",
    ),
    MappingRule(
        rule_id="shopify-price-review-v1", provider="shopify",
        source_path="Price", concept_id="pricing.sales.amount",
        transforms=("to_decimal",), approved=False,
        description="Requires currency and price context before synchronization.",
    ),
    # Actual normalized fields exposed by SyncCore's current Shopify connector.
    MappingRule(
        rule_id="shopify-connector-external-id-v1", provider="shopify",
        source_path="external_id", concept_id="product.identifier.shopify_product_id",
        transforms=("trim",), approved=True,
        description="Shopify connector DTO product identifier; distinct from SKU.",
    ),
    MappingRule(
        rule_id="shopify-connector-title-v1", provider="shopify",
        source_path="title", concept_id="product.name",
        transforms=("trim", "normalize_whitespace"), approved=True,
        description="Shopify connector DTO product title.",
    ),

    MappingRule(
        rule_id="shopify-connector-single-variant-sku-v1", provider="shopify",
        source_path="sku", concept_id="product.sku",
        transforms=("trim",), approved=True,
        description="Uses the sole variant SKU only when the Shopify product contains exactly one variant.",
    ),
    MappingRule(
        rule_id="shopify-total-inventory-review-v1", provider="shopify",
        source_path="total_inventory", concept_id="inventory.on_hand.value",
        transforms=("to_decimal",), approved=False,
        description="Aggregate total inventory requires quantity/location interpretation before mapping.",
    ),
 )


def get_default_product_rules(provider: str) -> tuple[MappingRule, ...]:
    normalized = provider.strip().lower()
    return tuple(rule for rule in DEFAULT_PRODUCT_RULES if rule.provider == normalized)