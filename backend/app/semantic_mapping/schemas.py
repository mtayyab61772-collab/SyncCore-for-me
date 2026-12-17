"""Pydantic canonical data contracts for SyncCore Product v1."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class CanonicalModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceReference(CanonicalModel):
    provider: str
    record_id: str | None = None


class ProductAttributes(CanonicalModel):
    name: str | None = None
    description: str | None = None
    sku: str | None = None


class QuantityValue(CanonicalModel):
    value: Decimal | None = None
    unit: str | None = None
    location_id: str | None = None


class InventoryAttributes(CanonicalModel):
    on_hand: QuantityValue = Field(default_factory=QuantityValue)
    reserved: QuantityValue = Field(default_factory=QuantityValue)
    available: QuantityValue = Field(default_factory=QuantityValue)


class MoneyValue(CanonicalModel):
    amount: Decimal | None = None
    currency: str | None = None


class PricingAttributes(CanonicalModel):
    sales: MoneyValue = Field(default_factory=MoneyValue)
    cost: MoneyValue = Field(default_factory=MoneyValue)


class CanonicalProduct(CanonicalModel):
    """System-specific identifiers are preserved and never conflated with SKU."""

    entity_type: Literal["product"] = "product"
    schema_version: str = "1.0.0"
    source: SourceReference
    identifiers: dict[str, str] = Field(default_factory=dict)
    product: ProductAttributes = Field(default_factory=ProductAttributes)
    inventory: InventoryAttributes = Field(default_factory=InventoryAttributes)
    pricing: PricingAttributes = Field(default_factory=PricingAttributes)