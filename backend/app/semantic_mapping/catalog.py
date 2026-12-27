"""Versioned business concepts understood by SyncCore."""

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True, slots=True)
class SemanticConcept:
    concept_id: str
    target_path: str
    label: str
    description: str
    data_type: str
    schema_version: str = "1.0.0"
    unit: str | None = None
    required: bool = False


DEFAULT_CONCEPTS: tuple[SemanticConcept, ...] = (
    SemanticConcept("product.name", "product.name", "Product name",
                    "Human-readable name of the business product.", "string", required=True),
    SemanticConcept("product.description", "product.description", "Product description",
                    "Human-readable product description.", "string"),
    SemanticConcept("product.sku", "product.sku", "Stock keeping unit",
                    "Business SKU assigned to a stocked or sellable item.", "string"),
    SemanticConcept("product.identifier.external_item_id", "identifiers.external_item_id",
                    "External item ID", "External item record identifier; not assumed to be a SKU.", "string"),
    SemanticConcept("inventory.on_hand.value", "inventory.on_hand.value", "On-hand quantity",
                    "Physical quantity on hand at a specified location and stock context.", "decimal"),
    SemanticConcept("inventory.on_hand.unit", "inventory.on_hand.unit", "Inventory unit",
                    "Unit of measure for the associated inventory quantity.", "string"),
    SemanticConcept("inventory.on_hand.location_id", "inventory.on_hand.location_id", "Inventory location",
                    "Plant, warehouse, store or other inventory location.", "string"),
    SemanticConcept("inventory.reserved.value", "inventory.reserved.value", "Reserved quantity",
                    "Quantity allocated or reserved and not freely available.", "decimal"),
    SemanticConcept("inventory.available.value", "inventory.available.value", "Available quantity",
                    "Quantity explicitly reported as available by the source system.", "decimal"),
    SemanticConcept("pricing.sales.amount", "pricing.sales.amount", "Sales price",
                    "Configured selling price with currency and price context.", "decimal"),
    SemanticConcept("pricing.sales.currency", "pricing.sales.currency", "Sales price currency",
                    "ISO 4217 currency code for the sales price.", "string"),
    SemanticConcept("pricing.cost.amount", "pricing.cost.amount", "Cost price",
                    "Acquisition, standard or another explicitly defined product cost.", "decimal"),
    SemanticConcept("pricing.cost.currency", "pricing.cost.currency", "Cost price currency",
                    "ISO 4217 currency code for the cost price.", "string"),
)

# Product v1 keeps its established vocabulary above. The universal registry
# adds independent, versioned concepts for other business entity families.
from app.semantic_mapping.entity_catalog import DEFAULT_ENTITY_REGISTRY

_UNIVERSAL_CONCEPTS = tuple(
    SemanticConcept(
        concept_id=field.concept_id,
        target_path=field.target_path,
        label=field.name.replace("_", " ").title(),
        description=field.description or f"{entity.label} {field.name.replace('_', ' ')}.",
        data_type=field.data_type,
        schema_version=entity.schema_version,
        required=field.required,
    )
    for entity in DEFAULT_ENTITY_REGISTRY.list()
    if entity.entity_type != "product"
    for field in entity.fields
)

DEFAULT_CONCEPTS = DEFAULT_CONCEPTS + _UNIVERSAL_CONCEPTS


class SemanticConceptRegistry:
    """Read-only lookup for stable, versioned SyncCore business concepts."""

    def __init__(self, concepts: Iterable[SemanticConcept] = DEFAULT_CONCEPTS) -> None:
        indexed: dict[str, SemanticConcept] = {}
        for concept in concepts:
            if concept.concept_id in indexed:
                raise ValueError(f"Duplicate semantic concept: {concept.concept_id}")
            indexed[concept.concept_id] = concept
        self._concepts = indexed

    def get(self, concept_id: str) -> SemanticConcept:
        try:
            return self._concepts[concept_id]
        except KeyError as exc:
            raise KeyError(f"Unknown SyncCore semantic concept: {concept_id}") from exc

    def list(self, *, prefix: str | None = None) -> tuple[SemanticConcept, ...]:
        concepts = self._concepts.values()
        if prefix:
            concepts = (item for item in concepts if item.concept_id.startswith(prefix))
        return tuple(sorted(concepts, key=lambda item: item.concept_id))


DEFAULT_CONCEPT_REGISTRY = SemanticConceptRegistry()