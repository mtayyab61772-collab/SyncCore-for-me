"""Versioned provider-neutral business entity contracts for SyncCore.

The registry defines semantic fields, not vendor DTOs. Connector-specific
fields must be mapped to these concepts through explicit workspace rules.
No fuzzy matching or AI inference is performed.
"""
from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True, slots=True)
class CanonicalField:
    name: str
    data_type: str
    required: bool = False
    description: str = ""
    identity_candidate: bool = False
    sensitive: bool = False

@dataclass(frozen=True, slots=True)
class CanonicalEntity:
    entity_type: str
    label: str
    description: str
    schema_version: str
    fields: tuple[CanonicalField, ...]
    identity_policy: str = "explicit_review_only"

    def __post_init__(self) -> None:
        if not self.entity_type or not self.fields:
            raise ValueError("Canonical entity definitions require a key and fields.")
        names = [field.name for field in self.fields]
        if len(names) != len(set(names)):
            raise ValueError(f"Duplicate canonical field in {self.entity_type}.")

    @property
    def required_fields(self) -> tuple[str, ...]:
        return tuple(field.name for field in self.fields if field.required)

    @property
    def identity_candidates(self) -> tuple[str, ...]:
        return tuple(field.name for field in self.fields if field.identity_candidate)


# Compact DSL: (field_name, data_type, required, identity_candidate, sensitive)
def _fields(spec: str) -> tuple[CanonicalField, ...]:
    result = []
    for entry in spec.split():
        parts = entry.split(":")
        name, data_type = parts[0], parts[1]
        required = "r" in parts[2:] if len(parts) > 2 else False
        identity = "i" in parts[2:] if len(parts) > 2 else False
        sensitive = "s" in parts[2:] if len(parts) > 2 else False
        result.append(CanonicalField(name, data_type, required, name.replace("_", " "), identity, sensitive))
    return tuple(result)


_PRODUCT_PATHS = {
    "identifier_netsuite_item_id": "identifiers.netsuite_item_id",
    "on_hand_quantity": "inventory.on_hand.value",
    "on_hand_unit": "inventory.on_hand.unit",
    "location_id": "inventory.on_hand.location_id",
    "reserved_quantity": "inventory.reserved.value",
    "available_quantity": "inventory.available.value",
    "sales_price": "pricing.sales.amount",
    "sales_currency": "pricing.sales.currency",
    "cost_price": "pricing.cost.amount",
    "cost_currency": "pricing.cost.currency",
}


def _product_fields() -> tuple[CanonicalField, ...]:
    names = (
        ("name", "string", True, False, False),
        ("description", "string", False, False, False),
        ("sku", "string", False, True, False),
        ("identifier_netsuite_item_id", "string", False, True, False),
        ("on_hand_quantity", "decimal", False, False, False),
        ("on_hand_unit", "string", False, False, False),
        ("location_id", "string", False, False, False),
        ("reserved_quantity", "decimal", False, False, False),
        ("available_quantity", "decimal", False, False, False),
        ("sales_price", "decimal", False, False, False),
        ("sales_currency", "currency", False, False, False),
        ("cost_price", "decimal", False, False, False),
        ("cost_currency", "currency", False, False, False),
    )
    return tuple(_EntityField(
        entity_type="product",
        name=item[0],
        data_type=item[1],
        required=item[2],
        description=item[0].replace("_", " "),
        identity_candidate=item[3],
        sensitive=item[4],
    ) for item in names)


_ENTITY_SPECS = (
    ("contact", "Contact", "A person record used by CRM, support and sales systems.",
     "first_name:string last_name:string full_name:string email:email:i:s phone:string:s job_title:string department:string lifecycle_stage:string company_id:string owner_id:string last_activity_at:datetime created_at:datetime updated_at:datetime"),
    ("company", "Company", "An organization or account record, distinct from its people.",
     "name:string:r legal_name:string domain:string:i website:url industry:string phone:string employee_count:integer annual_revenue:decimal revenue_currency:currency lifecycle_stage:string owner_id:string tax_id:string:s"),
    ("customer", "Customer", "A customer party or account used in commerce, ERP and billing systems.",
     "display_name:string:r customer_number:string:i email:email:s phone:string:s status:string currency:currency credit_limit:decimal tax_id:string:s company_id:string payment_terms:string"),
    ("supplier", "Supplier", "A vendor or supplier party used in procurement and ERP systems.",
     "name:string:r supplier_number:string:i email:email:s phone:string:s status:string currency:currency tax_id:string:s payment_terms:string lead_time_days:integer"),
    ("address", "Address", "A typed postal address associated with a party, location or transaction.",
     "address_type:string:r line1:string:r line2:string city:string region:string postal_code:string country_code:string:r country_name:string"),
    ("location", "Location", "A physical or logical business location.",
     "name:string:r code:string:i location_type:string address_id:string timezone:string status:string"),
    ("warehouse", "Warehouse", "A stock-holding facility or warehouse within a location network.",
     "name:string:r code:string:i location_id:string status:string capacity:decimal capacity_unit:string"),
    ("inventory_balance", "Inventory balance", "A quantity position for an item at a defined location and stock context.",
     "product_id:string sku:string warehouse_id:string:r location_id:string on_hand_quantity:decimal:r reserved_quantity:decimal available_quantity:decimal unit_of_measure:string:r stock_status:string as_of:datetime"),
    ("sales_order", "Sales order", "A customer order header and its commercial totals.",
     "order_number:string:r:i customer_id:string status:string:r currency:currency subtotal:decimal tax_amount:decimal total_amount:decimal placed_at:datetime updated_at:datetime shipping_address_id:string billing_address_id:string"),
    ("sales_order_line", "Sales order line", "A line item belonging to a sales order.",
     "order_id:string:r line_number:integer:r product_id:string sku:string description:string quantity:decimal:r unit_price:decimal currency:currency discount_amount:decimal tax_amount:decimal line_total:decimal"),
    ("purchase_order", "Purchase order", "A procurement order header issued to a supplier.",
     "order_number:string:r:i supplier_id:string status:string:r currency:currency total_amount:decimal ordered_at:datetime expected_at:datetime"),
    ("purchase_order_line", "Purchase order line", "A line item belonging to a purchase order.",
     "order_id:string:r line_number:integer:r product_id:string sku:string description:string quantity:decimal:r unit_price:decimal currency:currency line_total:decimal"),
    ("shipment", "Shipment", "A fulfilment or logistics shipment associated with an order.",
     "shipment_number:string:i order_id:string status:string carrier:string tracking_number:string:i shipped_at:datetime delivered_at:datetime ship_from_location_id:string ship_to_address_id:string"),
    ("invoice", "Invoice", "A receivable or payable invoice header.",
     "invoice_number:string:r:i customer_id:string supplier_id:string order_id:string status:string:r currency:currency subtotal:decimal tax_amount:decimal total_amount:decimal issued_at:datetime due_at:datetime paid_at:datetime"),
    ("invoice_line", "Invoice line", "A line item belonging to an invoice.",
     "invoice_id:string:r line_number:integer:r description:string quantity:decimal unit_price:decimal currency:currency line_total:decimal"),
    ("payment", "Payment", "A payment transaction associated with an invoice or party.",
     "payment_reference:string:r:i customer_id:string supplier_id:string invoice_id:string amount:decimal:r currency:currency:r status:string payment_method:string paid_at:datetime processor_reference:string:s"),
    ("employee", "Employee", "An employee or workforce identity record.",
     "employee_number:string:i first_name:string last_name:string email:email job_title:string department:string status:string manager_id:string start_date:date"),
)


@dataclass(frozen=True, slots=True)
class _EntityField(CanonicalField):
    entity_type: str = ""

    @property
    def concept_id(self) -> str:
        if self.entity_type == "product":
            product_ids = {
                "name": "product.name",
                "description": "product.description",
                "sku": "product.sku",
                "identifier_netsuite_item_id": "product.identifier.netsuite_item_id",
                "on_hand_quantity": "inventory.on_hand.value",
                "on_hand_unit": "inventory.on_hand.unit",
                "location_id": "inventory.on_hand.location_id",
                "reserved_quantity": "inventory.reserved.value",
                "available_quantity": "inventory.available.value",
                "sales_price": "pricing.sales.amount",
                "sales_currency": "pricing.sales.currency",
                "cost_price": "pricing.cost.amount",
                "cost_currency": "pricing.cost.currency",
            }
            return product_ids[self.name]
        return f"{self.entity_type}.{self.name}"

    @property
    def target_path(self) -> str:
        if self.entity_type == "product":
            return _PRODUCT_PATHS.get(self.name, "product." + self.name)
        return "attributes." + self.name


# Product v1 preserves its established field paths. Other entities share a
# provider-neutral attributes namespace, so a vendor DTO never defines the model.
PRODUCT_ENTITY = CanonicalEntity(
    "product", "Product",
    "A sellable, stocked or otherwise managed business item.",
    "1.0.0", _product_fields(),
)

def _build_entity(spec: tuple[str, str, str, str]) -> CanonicalEntity:
    entity_type, label, description, fields_spec = spec
    entity_fields = []
    for field in _fields(fields_spec):
        entity_fields.append(_EntityField(
            entity_type=entity_type,
            name=field.name,
            data_type=field.data_type,
            required=field.required,
            description=field.description,
            identity_candidate=field.identity_candidate,
            sensitive=field.sensitive,
        ))
    return CanonicalEntity(entity_type, label, description, "1.0.0", tuple(entity_fields))


class CanonicalEntityRegistry:
    def __init__(self, entities: Iterable[CanonicalEntity]) -> None:
        items = tuple(entities)
        self._entities = {entity.entity_type: entity for entity in items}
        if len(self._entities) != len(items):
            raise ValueError("Duplicate canonical entity type.")

    def get(self, entity_type: str) -> CanonicalEntity:
        key = entity_type.strip().lower()
        try:
            return self._entities[key]
        except KeyError:
            raise KeyError(f"Unsupported canonical entity type: {key}") from None

    def list(self) -> tuple[CanonicalEntity, ...]:
        return tuple(self._entities[key] for key in sorted(self._entities))


DEFAULT_ENTITY_REGISTRY = CanonicalEntityRegistry(
    (PRODUCT_ENTITY,) + tuple(_build_entity(spec) for spec in _ENTITY_SPECS)
)