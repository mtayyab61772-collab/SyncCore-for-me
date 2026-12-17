from app.services.schema_discovery import discover_schema


def test_schema_discovery_reports_nested_types_without_storing_sample_values():
    records = [
        {
            "external_id": "secret-record-1",
            "title": "Confidential Pump",
            "inventory": None,
            "variants": [{"sku": "PRIVATE-SKU", "price": "99.00"}],
        },
        {
            "external_id": "secret-record-2",
            "title": "Another Pump",
            "inventory": 12,
            "variants": [{"sku": "PRIVATE-SKU-2", "price": "100.00"}],
        },
    ]

    schema = discover_schema(records)
    paths = {field["path"]: field for field in schema["fields"]}

    assert paths["external_id"]["types"] == ["string"]
    assert paths["inventory"]["nullable"] is True
    assert paths["inventory"]["types"] == ["integer", "null"]
    assert paths["variants"]["types"] == ["array"]
    assert paths["variants[].sku"]["types"] == ["string"]
    serialized = str(schema)
    assert "Confidential Pump" not in serialized
    assert "PRIVATE-SKU" not in serialized
    assert "secret-record-1" not in serialized
    assert len(schema["schema_hash"]) == 64


def test_schema_discovery_is_deterministic_for_same_field_shapes():
    first = discover_schema([{"id": "1", "count": 2, "nested": {"active": True}}])
    second = discover_schema([{"id": "2", "count": 99, "nested": {"active": False}}])
    assert first["schema_hash"] == second["schema_hash"]