"""Read-only, sample-based provider schema discovery.

Only field paths, observed JSON types and presence/nullability counts are persisted.
Business record values are never stored in schema snapshots.
"""

import hashlib
import json
from collections import defaultdict
from typing import Any


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    return type(value).__name__


def discover_schema(
    records: list[dict[str, Any]],
    *,
    entity_type: str = "product",
) -> dict[str, Any]:
    """Infer a structural schema from bounded records without retaining values."""
    stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"types": set(), "present": 0, "nulls": 0}
    )

    def inspect_value(path: str, value: Any) -> None:
        if not path or path.split(".")[-1].startswith("__"):
            return
        item = stats[path]
        kind = _json_type(value)
        item["types"].add(kind)
        if value is None:
            item["nulls"] += 1
            return
        if isinstance(value, dict):
            for key, nested in value.items():
                inspect_value(f"{path}.{key}" if path else str(key), nested)
        elif isinstance(value, list):
            array_path = f"{path}[]"
            if not value:
                stats[array_path]["types"].add("unknown")
            for nested in value[:5]:
                inspect_value(array_path, nested)

    for record in records[:50]:
        if not isinstance(record, dict):
            continue
        for key, value in record.items():
            inspect_value(str(key), value)

    fields: list[dict[str, Any]] = []
    for path, item in sorted(stats.items()):
        types = sorted(item["types"])
        fields.append({
            "path": path,
            "types": types,
            "nullable": "null" in types,
            "present_in_sample": True,
            "examples_redacted": True,
        })

    canonical = json.dumps(fields, sort_keys=True, separators=(",", ":"))
    schema_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return {
        "entity_type": entity_type,
        "schema_format": "synccore-observed-json-shape-v1",
        "field_count": len(fields),
        "fields": fields,
        "schema_hash": schema_hash,
        "schema_version": f"v1-{schema_hash[:16]}",
        "sample_count": min(len(records), 50),
        "notice": (
            "Sample-based schema discovery. Field names, observed types and structure "
            "are retained; source record values are not stored."
        ),
    }