"""Workspace API for the provider-neutral multi-entity canonical mapping engine."""
import json
import re
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.database import get_db_session
from app.models import (
    SemanticMappingRuleRecord,
    SemanticSchemaSnapshot,
    WorkspaceMember,
)
from app.semantic_mapping.entity_catalog import DEFAULT_ENTITY_REGISTRY
from app.semantic_mapping.universal_engine import UniversalSemanticMappingEngine
from app.services.schema_discovery import discover_schema

router = APIRouter(
    prefix="/api/v1/workspaces/{workspace_id}/universal-mapping",
    tags=["universal-canonical-mapping"],
)


class UniversalPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_record: dict[str, Any]
    source_record_id: str | None = Field(default=None, max_length=255)


class UniversalSchemaDiscoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    records: list[dict[str, Any]] = Field(min_length=1, max_length=50)


async def _workspace_member(
    workspace_id: UUID,
    identity: AuthenticatedIdentity,
    session: AsyncSession,
) -> WorkspaceMember:
    member = await session.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.identity_provider == identity.issuer,
        WorkspaceMember.external_user_id == identity.subject,
        WorkspaceMember.status == "active",
    ))
    if member is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    return member


def _entity_payload(entity) -> dict[str, Any]:
    return {
        "entity_type": entity.entity_type,
        "label": entity.label,
        "description": entity.description,
        "schema_version": entity.schema_version,
        "required_fields": list(entity.required_fields),
        "identity_candidates": list(entity.identity_candidates),
        "identity_policy": entity.identity_policy,
        "fields": [
            {
                "name": field.name,
                "concept_id": field.concept_id,
                "target_path": field.target_path,
                "data_type": field.data_type,
                "required": field.required,
                "description": field.description,
                "identity_candidate": field.identity_candidate,
                "sensitive": field.sensitive,
            }
            for field in entity.fields
        ],
    }


@router.get("/catalog")
async def list_canonical_entity_catalog(
    workspace_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _workspace_member(workspace_id, identity, session)
    entities = [_entity_payload(item) for item in DEFAULT_ENTITY_REGISTRY.list()]
    return {
        "items": entities,
        "count": len(entities),
        "provider_neutral": True,
        "mapping_mode": "explicit_approved_rules_only",
        "notice": (
            "The catalog defines SyncCore canonical contracts, not provider connector coverage. "
            "A listed entity is not proof that any given CRM, ERP or ecommerce adapter can read or write it."
        ),
    }


@router.get("/catalog/{entity_type}")
async def get_canonical_entity_definition(
    workspace_id: UUID,
    entity_type: str,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _workspace_member(workspace_id, identity, session)
    try:
        entity = DEFAULT_ENTITY_REGISTRY.get(entity_type)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    return _entity_payload(entity)


@router.post("/preview/{provider}/{entity_type}")
async def preview_universal_canonical_mapping(
    workspace_id: UUID,
    provider: str,
    entity_type: str,
    body: UniversalPreviewRequest,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Map one supplied provider record with the workspace's approved rules.

    Values are processed in memory and are not stored. No provider read/write,
    cross-record matching, or destination execution occurs in this endpoint.
    """
    await _workspace_member(workspace_id, identity, session)
    normalized_provider = provider.strip().lower()
    normalized_entity = entity_type.strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,59}", normalized_provider):
        raise HTTPException(status_code=422, detail="Provider must be a normalized connector key.")
    try:
        DEFAULT_ENTITY_REGISTRY.get(normalized_entity)
    except KeyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    rows = (await session.scalars(select(SemanticMappingRuleRecord).where(
        SemanticMappingRuleRecord.workspace_id == workspace_id,
        SemanticMappingRuleRecord.provider == normalized_provider,
        SemanticMappingRuleRecord.entity_type == normalized_entity,
    ).order_by(
        SemanticMappingRuleRecord.source_path.asc(),
        SemanticMappingRuleRecord.version.desc(),
        SemanticMappingRuleRecord.created_at.desc(),
    ))).all()

    # Only the newest version for each provider field is active. A pending or
    # rejected new version therefore cannot fall back to a formerly approved
    # mapping and silently keep the old meaning.
    latest_by_source = {}
    for row in rows:
        latest_by_source.setdefault(row.source_path, row)

    try:
        result = UniversalSemanticMappingEngine().map_record(
            provider=normalized_provider,
            entity_type=normalized_entity,
            source_record=body.source_record,
            source_record_id=body.source_record_id,
            rules=list(latest_by_source.values()),
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {
        "mapping": result.model_dump(mode="json"),
        "workspace_id": str(workspace_id),
        "rules_evaluated": len(latest_by_source),
        "rules_applied": len(result.applied_rule_ids),
        "read_only": True,
        "writes_performed": 0,
        "execution_enabled": False,
        "notice": (
            "Deterministic canonical preview only. Only approved workspace rules are applied. "
            "Identity candidates are hints for human review, not automatic cross-provider matches. "
            "No provider data was read or changed, and this preview was not persisted."
        ),
    }


@router.post("/discover/{provider}/{entity_type}", status_code=201)
async def discover_universal_entity_schema(
    workspace_id: UUID,
    provider: str,
    entity_type: str,
    body: UniversalSchemaDiscoveryRequest,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Persist structure-only schema metadata from a bounded provider sample."""
    await _workspace_member(workspace_id, identity, session)
    normalized_provider = provider.strip().lower()
    normalized_entity = entity_type.strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,59}", normalized_provider):
        raise HTTPException(status_code=422, detail="Provider must be a normalized connector key.")
    try:
        DEFAULT_ENTITY_REGISTRY.get(normalized_entity)
        encoded = json.dumps(body.records, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except KeyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="Sample records must contain JSON-compatible values.") from None
    if len(encoded.encode("utf-8")) > 1_048_576:
        raise HTTPException(status_code=413, detail="Combined schema sample exceeds the 1 MiB limit.")

    observed = discover_schema(body.records, entity_type=normalized_entity)
    snapshot = SemanticSchemaSnapshot(
        workspace_id=workspace_id,
        integration_connection_id=None,
        provider=normalized_provider,
        entity_type=normalized_entity,
        schema_version=observed["schema_version"],
        schema_hash=observed["schema_hash"],
        field_count=observed["field_count"],
        sample_count=observed["sample_count"],
        schema_json={
            "schema_format": observed["schema_format"],
            "fields": observed["fields"],
            "notice": observed["notice"],
        },
        source_metadata_json={
            "ingestion": "workspace_submitted_sample",
            "read_only": True,
            "record_values_persisted": False,
            "sample_count": observed["sample_count"],
        },
        discovered_by=identity.subject,
    )
    session.add(snapshot)
    await session.commit()
    await session.refresh(snapshot)
    return {
        "snapshot": {
            "id": str(snapshot.id),
            "workspace_id": str(snapshot.workspace_id),
            "provider": snapshot.provider,
            "entity_type": snapshot.entity_type,
            "schema_version": snapshot.schema_version,
            "schema_hash": snapshot.schema_hash,
            "field_count": snapshot.field_count,
            "sample_count": snapshot.sample_count,
            "schema": snapshot.schema_json,
            "source_metadata": snapshot.source_metadata_json,
            "discovered_by": snapshot.discovered_by,
        },
        "notice": (
            "Only field paths, observed JSON types and schema statistics were persisted. "
            "The sample business record values were not stored."
        ),
    }


@router.get("/schemas")
async def list_universal_schema_snapshots(
    workspace_id: UUID,
    provider: str | None = Query(default=None, max_length=60),
    entity_type: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=50, ge=1, le=200),
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _workspace_member(workspace_id, identity, session)
    statement = select(SemanticSchemaSnapshot).where(
        SemanticSchemaSnapshot.workspace_id == workspace_id
    )
    if provider:
        statement = statement.where(SemanticSchemaSnapshot.provider == provider.strip().lower())
    if entity_type:
        statement = statement.where(SemanticSchemaSnapshot.entity_type == entity_type.strip().lower())
    rows = (await session.scalars(
        statement.order_by(SemanticSchemaSnapshot.discovered_at.desc()).limit(limit)
    )).all()
    return {
        "items": [
            {
                "id": str(row.id),
                "provider": row.provider,
                "entity_type": row.entity_type,
                "schema_version": row.schema_version,
                "schema_hash": row.schema_hash,
                "field_count": row.field_count,
                "sample_count": row.sample_count,
                "schema": row.schema_json,
                "source_metadata": row.source_metadata_json,
                "discovered_at": row.discovered_at,
            }
            for row in rows
        ],
        "count": len(rows),
    }