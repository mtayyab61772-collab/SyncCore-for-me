from app.main import app
from app.semantic_mapping.entity_catalog import DEFAULT_ENTITY_REGISTRY

entities = DEFAULT_ENTITY_REGISTRY.list()
assert len(entities) == 18, len(entities)
assert app.title == "NEXAFAB SyncCore API"
print({
    "application_import": "PASS",
    "api_title": app.title,
    "canonical_entities": len(entities),
    "entity_types": [item.entity_type for item in entities],
})