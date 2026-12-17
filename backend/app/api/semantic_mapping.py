"""Workspace-scoped schema discovery and deterministic mapping APIs."""

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.connectors.sap_s4hana import SAPAPIError, SAPS4HANAConnector
from app.connectors.shopify import ShopifyAPIError, ShopifyConnector
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.database import get_db_session
from app.models import (
    SemanticConceptRecord,
    SemanticMappingApprovalAudit,
    SemanticMappingRuleRecord,
    SemanticSchemaSnapshot,
    WorkspaceMember,
)
from app.semantic_mapping.catalog import DEFAULT_CONCEPT_REGISTRY
from app.semantic_mapping.engine import SemanticMappingEngine
from app.semantic_mapping.rules import (
    DEFAULT_PRODUCT_RULES,
    MappingRule,
    TransformOperation,
)
from app.services.schema_discovery import discover_schema

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/semantic-mapping", tags=["semantic-mapping"])

_settings = get_settings()
shopify_connector = ShopifyConnector(_settings)
sap_connector = SAPS4HANAConnector(_settings)


class MappingRuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_path: str = Field(min_length=1, max_length=255)
    concept_id: str = Field(min_length=1, max_length=160)
    transforms: tuple[TransformOperation, ...] = ()
    value_map: dict[str, Any] | None = None
    description: str = Field(default="", max_length=1000)

    @field_validator("source_path", "concept_id")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized or normalized.startswith(".") or normalized.endswith(".") or ".." in normalized:
            raise ValueError("A valid non-empty field path and concept ID are required.")
        return normalized


class ApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved: bool
    note: str = Field(default="", max_length=1000)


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


def _require_mapping_admin(member: WorkspaceMember) -> None:
    if member.role not in {"owner", "admin"}:
        raise HTTPException(status_code=403, detail="Workspace owner or admin role is required for mapping changes.")


def _concept_payload(concept: SemanticConceptRecord) -> dict[str, Any]:
    return {
        "concept_id": concept.concept_id,
        "target_path": concept.target_path,
        "label": concept.label,
        "description": concept.description,
        "data_type": concept.data_type,
        "schema_version": concept.schema_version,
        "unit": concept.unit,
        "required": concept.required,
    }


def _rule_payload(rule: SemanticMappingRuleRecord) -> dict[str, Any]:
    return {
        "id": str(rule.id),
        "provider": rule.provider,
        "entity_type": rule.entity_type,
        "source_path": rule.source_path,
        "concept_id": rule.concept_id,
        "transforms": rule.transforms_json or [],
        "value_map": rule.value_map_json,
        "approved": rule.approved,
        "approval_status": rule.approval_status,
        "version": rule.version,
        "description": rule.description,
        "created_by": rule.created_by,
        "approved_by": rule.approved_by,
        "approved_at": rule.approved_at,
        "created_at": rule.created_at,
        "updated_at": rule.updated_at,
    }


def _schema_payload(snapshot: SemanticSchemaSnapshot) -> dict[str, Any]:
    return {
        "id": str(snapshot.id),
        "provider": snapshot.provider,
        "entity_type": snapshot.entity_type,
        "schema_version": snapshot.schema_version,
        "schema_hash": snapshot.schema_hash,
        "field_count": snapshot.field_count,
        "sample_count": snapshot.sample_count,
        "schema": snapshot.schema_json,
        "source_metadata": snapshot.source_metadata_json,
        "discovered_by": snapshot.discovered_by,
        "discovered_at": snapshot.discovered_at,
    }


async def _ensure_concepts(session: AsyncSession) -> None:
    existing = set((await session.scalars(
        select(SemanticConceptRecord.concept_id).where(
            SemanticConceptRecord.schema_version == "1.0.0"
        )
    )).all())
    for concept in DEFAULT_CONCEPT_REGISTRY.list():
        if concept.concept_id in existing:
            continue
        session.add(SemanticConceptRecord(
            concept_id=concept.concept_id,
            target_path=concept.target_path,
            label=concept.label,
            description=concept.description,
            data_type=concept.data_type,
            schema_version=concept.schema_version,
            unit=concept.unit,
            required=concept.required,
        ))
    await session.flush()


async def _ensure_provider_rules(
    workspace_id: UUID,
    provider: str,
    actor_id: str,
    session: AsyncSession,
) -> list[SemanticMappingRuleRecord]:
    rows = list((await session.scalars(
        select(SemanticMappingRuleRecord).where(
            SemanticMappingRuleRecord.workspace_id == workspace_id,
            SemanticMappingRuleRecord.provider == provider,
            SemanticMappingRuleRecord.entity_type == "product",
        ).order_by(SemanticMappingRuleRecord.created_at.asc())
    )).all())
    if rows:
        return rows

    for rule in DEFAULT_PRODUCT_RULES:
        if rule.provider != provider:
            continue
        session.add(SemanticMappingRuleRecord(
            workspace_id=workspace_id,
            provider=provider,
            entity_type=rule.entity_type,
            source_path=rule.source_path,
            concept_id=rule.concept_id,
            transforms_json=list(rule.transforms),
            value_map_json=rule.value_map,
            approved=rule.approved,
            approval_status="approved" if rule.approved else "pending",
            version=1,
            description=rule.description,
            created_by=actor_id,
            approved_by=actor_id if rule.approved else None,
            approved_at=datetime.now(timezone.utc) if rule.approved else None,
        ))
    await session.flush()
    return list((await session.scalars(
        select(SemanticMappingRuleRecord).where(
            SemanticMappingRuleRecord.workspace_id == workspace_id,
            SemanticMappingRuleRecord.provider == provider,
            SemanticMappingRuleRecord.entity_type == "product",
        ).order_by(SemanticMappingRuleRecord.created_at.asc())
    )).all())


async def _fetch_provider_products(provider: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fetch a bounded, read-only sample using the app's existing configured connectors."""
    settings = get_settings()
    if provider == "shopify":
        if not settings.shopify_is_configured:
            raise HTTPException(
                status_code=409,
                detail="Shopify discovery is unavailable: the application Shopify connector is not configured.",
            )
        try:
            result = await shopify_connector.get_products(first=25)
        except ShopifyAPIError as exc:
            raise HTTPException(status_code=502, detail=f"Shopify schema discovery failed: {exc}") from None
        return list(result.get("items") or []), {
            "api": "Shopify Admin GraphQL",
            "connector_scope": "application_configured_credentials",
            "read_only": True,
            "writes_performed": 0,
            "has_more_records": bool(result.get("has_next_page")),
        }

    if provider == "sap_s4hana":
        if not settings.sap_is_configured:
            raise HTTPException(
                status_code=409,
                detail="SAP discovery is unavailable: the application SAP sandbox connector is not configured.",
            )
        try:
            result = await sap_connector.get_collection(
                "products",
                top=25,
                expand="to_Description,to_Plant,to_ProductUnitsOfMeasure",
            )
        except SAPAPIError as exc:
            raise HTTPException(status_code=502, detail=f"SAP schema discovery failed: {exc}") from None
        return list(result.get("items") or []), {
            "api": "SAP S/4HANA Cloud OData V2 A_Product",
            "connector_scope": "application_configured_credentials",
            "environment": "public_sandbox",
            "read_only": True,
            "writes_performed": 0,
            "has_more_records": bool((result.get("pagination") or {}).get("next_page_available")),
        }

    raise HTTPException(
        status_code=422,
        detail="Schema discovery currently supports the implemented Shopify and SAP S/4HANA connectors only.",
    )


@router.get("/concepts")
async def list_semantic_concepts(
    workspace_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _workspace_member(workspace_id, identity, session)
    await _ensure_concepts(session)
    await session.commit()
    concepts = (await session.scalars(
        select(SemanticConceptRecord).where(
            SemanticConceptRecord.schema_version == "1.0.0"
        ).order_by(SemanticConceptRecord.concept_id.asc())
    )).all()
    return {"items": [_concept_payload(item) for item in concepts], "count": len(concepts)}


@router.post("/discover/{provider}", status_code=201)
async def discover_provider_schema(
    workspace_id: UUID,
    provider: str,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    member = await _workspace_member(workspace_id, identity, session)
    provider = provider.strip().lower()
    records, source_metadata = await _fetch_provider_products(provider)
    if not records:
        raise HTTPException(status_code=502, detail="The connector returned no product records to inspect.")

    observed = discover_schema(records)
    await _ensure_concepts(session)
    rules = await _ensure_provider_rules(workspace_id, provider, identity.subject, session)
    snapshot = SemanticSchemaSnapshot(
        workspace_id=workspace_id,
        integration_connection_id=None,
        provider=provider,
        entity_type="product",
        schema_version=observed["schema_version"],
        schema_hash=observed["schema_hash"],
        field_count=observed["field_count"],
        sample_count=observed["sample_count"],
        schema_json={
            "schema_format": observed["schema_format"],
            "fields": observed["fields"],
            "notice": observed["notice"],
        },
        source_metadata_json=source_metadata,
        discovered_by=identity.subject,
    )
    session.add(snapshot)
    try:
        await session.commit()
        await session.refresh(snapshot)
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Unable to persist the discovered schema snapshot.") from None

    return {
        "snapshot": _schema_payload(snapshot),
        "seeded_default_rules": len(rules),
        "notice": (
            "Schema was inspected from live connector sample records. Field values were not stored. "
            "The connector currently uses application-level credentials, not the selected workspace's "
            "IntegrationConnection credentials."
        ),
    }


@router.get("/schemas")
async def list_schema_snapshots(
    workspace_id: UUID,
    provider: str | None = Query(default=None, max_length=60),
    limit: int = Query(default=20, ge=1, le=100),
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _workspace_member(workspace_id, identity, session)
    statement = select(SemanticSchemaSnapshot).where(
        SemanticSchemaSnapshot.workspace_id == workspace_id
    )
    if provider:
        statement = statement.where(SemanticSchemaSnapshot.provider == provider.strip().lower())
    rows = (await session.scalars(
        statement.order_by(SemanticSchemaSnapshot.discovered_at.desc()).limit(limit)
    )).all()
    return {"items": [_schema_payload(item) for item in rows], "count": len(rows)}


@router.get("/rules")
async def list_mapping_rules(
    workspace_id: UUID,
    provider: str | None = Query(default=None, max_length=60),
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _workspace_member(workspace_id, identity, session)
    statement = select(SemanticMappingRuleRecord).where(
        SemanticMappingRuleRecord.workspace_id == workspace_id
    )
    if provider:
        statement = statement.where(SemanticMappingRuleRecord.provider == provider.strip().lower())
    rows = (await session.scalars(statement.order_by(
        SemanticMappingRuleRecord.provider.asc(),
        SemanticMappingRuleRecord.source_path.asc(),
        SemanticMappingRuleRecord.version.desc(),
    ))).all()
    return {"items": [_rule_payload(item) for item in rows], "count": len(rows)}


@router.post("/rules", status_code=201)
async def create_mapping_rule(
    workspace_id: UUID,
    provider: str,
    body: MappingRuleCreate,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    member = await _workspace_member(workspace_id, identity, session)
    _require_mapping_admin(member)
    normalized_provider = provider.strip().lower()
    try:
        DEFAULT_CONCEPT_REGISTRY.get(body.concept_id)
        validated = MappingRule(
            rule_id="custom-pending",
            provider=normalized_provider,
            source_path=body.source_path,
            concept_id=body.concept_id,
            transforms=body.transforms,
            value_map=body.value_map,
            approved=False,
            description=body.description,
        )
    except (KeyError, ValidationError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    current_versions = (await session.scalars(select(
        SemanticMappingRuleRecord.version
    ).where(
        SemanticMappingRuleRecord.workspace_id == workspace_id,
        SemanticMappingRuleRecord.provider == normalized_provider,
        SemanticMappingRuleRecord.entity_type == "product",
        SemanticMappingRuleRecord.source_path == validated.source_path,
    ))).all()
    next_version = max(current_versions, default=0) + 1
    record = SemanticMappingRuleRecord(
        workspace_id=workspace_id,
        provider=normalized_provider,
        entity_type="product",
        source_path=validated.source_path,
        concept_id=validated.concept_id,
        transforms_json=list(validated.transforms),
        value_map_json=validated.value_map,
        approved=False,
        approval_status="pending",
        version=next_version,
        description=validated.description,
        created_by=identity.subject,
    )
    session.add(record)
    try:
        await session.commit()
        await session.refresh(record)
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="A mapping rule with this source path and version already exists.") from None
    return _rule_payload(record)


@router.post("/rules/{rule_id}/approval")
async def set_mapping_rule_approval(
    workspace_id: UUID,
    rule_id: UUID,
    body: ApprovalRequest,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    member = await _workspace_member(workspace_id, identity, session)
    _require_mapping_admin(member)
    rule = await session.scalar(select(SemanticMappingRuleRecord).where(
        SemanticMappingRuleRecord.id == rule_id,
        SemanticMappingRuleRecord.workspace_id == workspace_id,
    ))
    if rule is None:
        raise HTTPException(status_code=404, detail="Mapping rule not found.")

    previous = rule.approved
    rule.approved = body.approved
    rule.approval_status = "approved" if body.approved else "rejected"
    rule.approved_by = identity.subject if body.approved else None
    rule.approved_at = datetime.now(timezone.utc) if body.approved else None
    rule.updated_at = datetime.now(timezone.utc)
    session.add(SemanticMappingApprovalAudit(
        workspace_id=workspace_id,
        mapping_rule_id=rule.id,
        action="approved" if body.approved else ("revoked" if previous else "rejected"),
        previous_approved=previous,
        new_approved=body.approved,
        note=body.note.strip(),
        actor_id=identity.subject,
    ))
    await session.commit()
    await session.refresh(rule)
    return {"rule": _rule_payload(rule), "message": "Mapping rule approved." if body.approved else "Mapping rule rejected."}


@router.get("/approval-history")
async def list_mapping_approval_history(
    workspace_id: UUID,
    limit: int = Query(default=100, ge=1, le=500),
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _workspace_member(workspace_id, identity, session)
    rows = (await session.scalars(select(SemanticMappingApprovalAudit).where(
        SemanticMappingApprovalAudit.workspace_id == workspace_id
    ).order_by(SemanticMappingApprovalAudit.created_at.desc()).limit(limit))).all()
    return {"items": [{
        "id": str(item.id),
        "mapping_rule_id": str(item.mapping_rule_id),
        "action": item.action,
        "previous_approved": item.previous_approved,
        "new_approved": item.new_approved,
        "note": item.note,
        "actor_id": item.actor_id,
        "created_at": item.created_at,
    } for item in rows], "count": len(rows)}


@router.post("/preview/{provider}")
async def preview_provider_mapping(
    workspace_id: UUID,
    provider: str,
    limit: int = Query(default=10, ge=1, le=25),
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _workspace_member(workspace_id, identity, session)
    normalized_provider = provider.strip().lower()
    records, source_metadata = await _fetch_provider_products(normalized_provider)
    if not records:
        raise HTTPException(status_code=502, detail="The connector returned no product records to map.")

    persisted = await _ensure_provider_rules(
        workspace_id, normalized_provider, identity.subject, session
    )
    await session.commit()
    active_rules = [
        MappingRule(
            rule_id=str(item.id),
            provider=item.provider,
            entity_type="product",
            source_path=item.source_path,
            concept_id=item.concept_id,
            transforms=tuple(item.transforms_json or []),
            value_map=item.value_map_json,
            approved=item.approved,
            rejected=item.approval_status == "rejected",
            version=str(item.version),
            description=item.description,
        )
        for item in persisted
    ]
    engine = SemanticMappingEngine()
    mapped_items = []
    counts = {"ready": 0, "needs_review": 0, "invalid": 0}
    for source in records[:limit]:
        source_id = (
            source.get("external_id") or source.get("Product")
            or source.get("Material") or source.get("id")
        )
        result = engine.map_record(
            provider=normalized_provider,
            source_record=source,
            source_record_id=str(source_id) if source_id is not None else None,
            rules=active_rules,
        )
        counts[result.status] += 1
        mapped_items.append(result.model_dump(mode="json"))

    return {
        "provider": normalized_provider,
        "entity_type": "product",
        "summary": {"records_reviewed": len(mapped_items), **counts},
        "items": mapped_items,
        "source_metadata": source_metadata,
        "read_only": True,
        "writes_performed": 0,
        "notice": (
            "This is a read-only mapping preview. Only approved deterministic rules are applied. "
            "Pending rules are reported for approval; no source or destination records are changed."
        ),
    }