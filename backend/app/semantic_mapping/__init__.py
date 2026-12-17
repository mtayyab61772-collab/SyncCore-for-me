"""Deterministic, non-AI semantic mapping foundation for SyncCore."""

from app.semantic_mapping.catalog import DEFAULT_CONCEPT_REGISTRY, SemanticConcept
from app.semantic_mapping.engine import MappingResult, SemanticMappingEngine
from app.semantic_mapping.rules import DEFAULT_PRODUCT_RULES, MappingRule

__all__ = [
    "DEFAULT_CONCEPT_REGISTRY",
    "DEFAULT_PRODUCT_RULES",
    "MappingResult",
    "MappingRule",
    "SemanticConcept",
    "SemanticMappingEngine",
]