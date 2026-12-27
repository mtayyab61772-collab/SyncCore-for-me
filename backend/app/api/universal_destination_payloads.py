"""Workspace-scoped universal destination mapping and preview endpoints.

All returned payloads are staging previews against a workspace-supplied schema.
This router does not call provider APIs or authorize execution.
"""
import hashlib
import json
import re
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.database import get_db_session
from app.models import (
    DestinationMappingRule,
    DestinationMappingRuleAudit,
    UniversalDestinationPayloadPreview,
    WorkspaceMember,
)
from app.semantic_mapping.entity_catalog import DEFAULT_ENTITY_REGISTRY
from app.semantic_mapping.rules import TransformOperation
from app.services.universal_destination_payloads import (
    UniversalDestinationPayloadError,
    build_universal_destination_payload_preview,
)

router = APIRouter(
    prefix="/api/v1/workspaces/{workspace_id}/universal-sync",
    tags=["universal-destination-previews"],
)
_PROVIDER_RE = re.compile(r"^[a-z][a-z0-9_]{1,59}$")
_PATH_RE = re.compile(r"^(?!.*(?:^|\.)__)[A-Za-z_][A-Za-z0-9_-]*(?:\.(?:[A-Za-z_][A-Za-z0-9_-]*|[0-9]{1,3}))*$")
_TARGET_TYPES = {"string", "email", "currency", "url", "decimal", "integer", "boolean", "date", "datetime"}


class UniversalDestinationRuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    canonical_path: str = Field(min_length=1, max_length=255)
    target_path: str = Field(min_length=1, max_length=255)
    transforms: tuple[TransformOperation, ...] = ()
    value_map: dict[str, Any] | None = None
    description: str = Field(default="", max_length=1000)

    @field_validator("canonical_path", "target_path")
    @classmethod
    def normalize_path(cls, value: str) -> str:
        normalized = value.strip()
        if not _PATH_RE.fullmatch(normalized):
            raise ValueError("A safe, dot-separated field path is required.")
        return normalized


class UniversalDestinationRuleApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved: bool
    note: str = Field(default="", max_length=1000)


class UniversalTargetField(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["string", "email", "currency", "url", "decimal", "integer", "boolean", "date", "datetime"]
    required: bool = False


class UniversalTargetSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract_id: str = Field(min_length=1, max_length=120)
    version: str = Field(min_length=1, max_length=40)
    entity_type: str | None = Field(default=None, max_length=40)
    fields: dict[str, UniversalTargetField] = Field(min_length=1, max_length=500)
    required_fields: list[str] = Field(default_factory=list, max_length=500)

    @field_validator("fields")
    @classmethod
    def validate_field_paths(cls, value: dict[str, UniversalTargetField]):
        for path in value:
            if not _PATH_RE.fullmatch(path) or len(path) > 255:
                raise ValueError("Target schema contains an invalid field path.")
        return value

    @model_validator(mode="after")
    def validate_required_fields(self):
        if len(set(self.required_fields)) != len(self.required_fields):
            raise ValueError("Required target fields must be unique.")
        if any(path not in self.fields for path in self.required_fields):
            raise ValueError("Every required target field must exist in fields.")
        for path, spec in self.fields.items():
            if spec.required and path not in self.required_fields:
                raise ValueError("Field-level required flags must also appear in required_fields.")
        return self


class UniversalDestinationPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    canonical: dict[str, Any]
    target_schema: UniversalTargetSchema

    @field_validator("canonical")
    @classmethod
    def validate_canonical_size(cls, value: dict[str, Any]):
        try:
            size = len(json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8"))
        except (TypeError, ValueError):
            raise ValueError("Canonical record must be valid finite JSON.") from None
        if size > 262_144:
            raise ValueError("Canonical record exceeds the 256 KiB preview limit.")
        return value


async def _member(workspace_id: UUID, identity: AuthenticatedIdentity, session: AsyncSession) -> WorkspaceMember:
    row = await session.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.identity_provider == identity.issuer,
        WorkspaceMember.external_user_id == identity.subject,
        WorkspaceMember.status == "active",
    ))
    if row is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    return row


def _require_admin(member: WorkspaceMember) -> None:
    if member.role not in {"owner", "admin"}:
        raise HTTPException(status_code=403, detail="Workspace owner or admin role is required.")


def _provider_key(provider: str) -> str:
    normalized = provider.strip().lower()
    if not _PROVIDER_RE.fullmatch(normalized):
        raise HTTPException(status_code=422, detail="Provider key is invalid.")
    return normalized


def _entity(entity_type: str):
    normalized = entity_type.strip().lower()
    try:
        return DEFAULT_ENTITY_REGISTRY.get(normalized)
    except KeyError:
        raise HTTPException(status_code=422, detail="Canonical entity type is not supported.") from None


def _rule_view(rule: DestinationMappingRule) -> dict[str, Any]:
    return {
        "id": str(rule.id),
        "provider": rule.provider,
        "entity_type": rule.entity_type,
        "canonical_path": rule.canonical_path,
        "target_path": rule.target_path,
        "transforms": rule.transforms_json or [],
        "value_map": rule.value_map_json,
        "approved": bool(rule.approved),
        "approval_status": rule.approval_status,
        "version": rule.version,
        "description": rule.description,
        "created_by": rule.created_by,
        "approved_by": rule.approved_by,
        "approved_at": rule.approved_at.isoformat() if rule.approved_at else None,
        "created_at": rule.created_at.isoformat() if rule.created_at else None,
    }


@router.get("/profiles/{provider}/{entity_type}/rules")
async def list_universal_destination_rules(
    workspace_id: UUID,
    provider: str,
    entity_type: str,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _member(workspace_id, identity, session)
    normalized_provider = _provider_key(provider)
    entity = _entity(entity_type)
    rows = (await session.scalars(select(DestinationMappingRule).where(
        DestinationMappingRule.workspace_id == workspace_id,
        DestinationMappingRule.provider == normalized_provider,
        DestinationMappingRule.entity_type == entity.entity_type,
    ).order_by(DestinationMappingRule.created_at.asc()))).all()
    return {
        "provider": normalized_provider,
        "entity_type": entity.entity_type,
        "canonical_schema_version": entity.schema_version,
        "canonical_fields": [
            {"path": field.target_path, "concept_id": field.concept_id,
             "type": field.data_type, "required": field.required, "sensitive": field.sensitive}
            for field in entity.fields
        ],
        "items": [_rule_view(row) for row in rows],
        "count": len(rows),
        "notice": "Rules are workspace-scoped and inert until approved. They generate staging previews only.",
    }


@router.post("/profiles/{provider}/{entity_type}/rules", status_code=201)
async def create_universal_destination_rule(
    workspace_id: UUID,
    provider: str,
    entity_type: str,
    body: UniversalDestinationRuleCreate,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    member = await _member(workspace_id, identity, session)
    _require_admin(member)
    normalized_provider = _provider_key(provider)
    entity = _entity(entity_type)
    allowed_paths = {field.target_path for field in entity.fields}
    if body.canonical_path not in allowed_paths:
        raise HTTPException(status_code=422, detail="Canonical source path is not part of the selected entity.")
    versions = (await session.scalars(select(DestinationMappingRule.version).where(
        DestinationMappingRule.workspace_id == workspace_id,
        DestinationMappingRule.provider == normalized_provider,
        DestinationMappingRule.entity_type == entity.entity_type,
        DestinationMappingRule.target_path == body.target_path,
    ))).all()
    rule = DestinationMappingRule(
        workspace_id=workspace_id,
        provider=normalized_provider,
        entity_type=entity.entity_type,
        canonical_path=body.canonical_path,
        target_path=body.target_path,
        transforms_json=list(body.transforms),
        value_map_json=body.value_map,
        approved=False,
        approval_status="pending",
        version=max(versions, default=0) + 1,
        description=body.description.strip(),
        created_by=identity.subject,
    )
    session.add(rule)
    try:
        await session.commit()
        await session.refresh(rule)
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="A destination rule with this target path and version already exists.") from None
    return {"rule": _rule_view(rule), "message": "Universal destination rule created and is pending approval."}


@router.post("/profiles/{provider}/{entity_type}/rules/{rule_id}/approval")
async def approve_universal_destination_rule(
    workspace_id: UUID,
    provider: str,
    entity_type: str,
    rule_id: UUID,
    body: UniversalDestinationRuleApproval,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    member = await _member(workspace_id, identity, session)
    _require_admin(member)
    normalized_provider = _provider_key(provider)
    entity = _entity(entity_type)
    rule = await session.scalar(select(DestinationMappingRule).where(
        DestinationMappingRule.id == rule_id,
        DestinationMappingRule.workspace_id == workspace_id,
        DestinationMappingRule.provider == normalized_provider,
        DestinationMappingRule.entity_type == entity.entity_type,
    ))
    if rule is None:
        raise HTTPException(status_code=404, detail="Universal destination rule was not found.")
    previous = bool(rule.approved)
    rule.approved = body.approved
    rule.approval_status = "approved" if body.approved else "rejected"
    rule.approved_by = identity.subject if body.approved else None
    from datetime import datetime, timezone
    rule.approved_at = datetime.now(timezone.utc) if body.approved else None
    rule.updated_at = datetime.now(timezone.utc)
    session.add(DestinationMappingRuleAudit(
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
    return {"rule": _rule_view(rule), "message": "Universal destination rule approval state updated."}


@router.post("/payload-previews/{provider}/{entity_type}")
async def preview_universal_destination_payload(
    workspace_id: UUID,
    provider: str,
    entity_type: str,
    body: UniversalDestinationPreviewRequest,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _member(workspace_id, identity, session)
    normalized_provider = _provider_key(provider)
    entity = _entity(entity_type)
    if body.target_schema.entity_type not in {None, entity.entity_type}:
        raise HTTPException(status_code=422, detail="Target schema entity_type does not match the request.")
    rows = (await session.scalars(select(DestinationMappingRule).where(
        DestinationMappingRule.workspace_id == workspace_id,
        DestinationMappingRule.provider == normalized_provider,
        DestinationMappingRule.entity_type == entity.entity_type,
    ).order_by(DestinationMappingRule.created_at.asc()))).all()
    try:
        result = build_universal_destination_payload_preview(
            provider=normalized_provider,
            entity_type=entity.entity_type,
            canonical=body.canonical,
            target_schema=body.target_schema.model_dump(),
            rules=rows,
        )
    except UniversalDestinationPayloadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    target_schema_data = body.target_schema.model_dump(mode="json")
    target_schema_hash = hashlib.sha256(
        json.dumps(
            target_schema_data, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()
    preview_hash_input = {
        "workspace_id": str(workspace_id),
        "provider": normalized_provider,
        "entity_type": entity.entity_type,
        "target_schema_hash": target_schema_hash,
        "preview": result,
    }
    preview_hash = hashlib.sha256(
        json.dumps(
            preview_hash_input, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), default=str,
        ).encode("utf-8")
    ).hexdigest()
    record = UniversalDestinationPayloadPreview(
        workspace_id=workspace_id,
        provider=normalized_provider,
        entity_type=entity.entity_type,
        canonical_schema_version=result["canonical_schema_version"],
        target_contract_id=result["target_contract_id"],
        target_contract_version=result["target_contract_version"],
        target_schema_hash=target_schema_hash,
        preview_hash=preview_hash,
        status=result["status"],
        rule_count=len(rows),
        applied_rule_count=len(result["applied_rule_ids"]),
        preview_json=result,
        created_by=identity.subject,
    )
    session.add(record)
    await session.commit()
    await session.refresh(record)
    return {
        "preview_id": str(record.id),
        "preview_hash": record.preview_hash,
        "target_schema_hash": record.target_schema_hash,
        "preview": result,
        "rule_count": len(rows),
        "writes_performed": 0,
        "execution_enabled": False,
        "notice": (
            "This is a persistent preview against a workspace-supplied target schema. The schema has not been verified "
            "against a live provider API. The original canonical input is not stored. No provider API call or "
            "business-record write was performed."
        ),
    }


def _universal_preview_history_item(row: UniversalDestinationPayloadPreview) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "provider": row.provider,
        "entity_type": row.entity_type,
        "canonical_schema_version": row.canonical_schema_version,
        "target_contract_id": row.target_contract_id,
        "target_contract_version": row.target_contract_version,
        "target_schema_hash": row.target_schema_hash,
        "preview_hash": row.preview_hash,
        "status": row.status,
        "rule_count": row.rule_count,
        "applied_rule_count": row.applied_rule_count,
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "execution_enabled": False,
        "writes_performed": 0,
    }


@router.get("/payload-previews")
async def list_universal_destination_payload_previews(
    workspace_id: UUID,
    provider: str | None = Query(default=None, min_length=2, max_length=60),
    entity_type: str | None = Query(default=None, min_length=2, max_length=40),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _member(workspace_id, identity, session)
    statement = select(UniversalDestinationPayloadPreview).where(
        UniversalDestinationPayloadPreview.workspace_id == workspace_id
    )
    if provider is not None:
        statement = statement.where(
            UniversalDestinationPayloadPreview.provider == _provider_key(provider)
        )
    if entity_type is not None:
        entity = _entity(entity_type)
        statement = statement.where(
            UniversalDestinationPayloadPreview.entity_type == entity.entity_type
        )
    rows = (
        await session.scalars(
            statement.order_by(
                UniversalDestinationPayloadPreview.created_at.desc(),
                UniversalDestinationPayloadPreview.id.desc(),
            ).offset(offset).limit(limit + 1)
        )
    ).all()
    has_more = len(rows) > limit
    items = rows[:limit]
    return {
        "items": [_universal_preview_history_item(row) for row in items],
        "count": len(items),
        "limit": limit,
        "offset": offset,
        "has_more": has_more,
        "notice": "History is workspace-scoped. All saved records are non-executable previews.",
    }


@router.get("/payload-previews/{preview_id}")
async def get_universal_destination_payload_preview(
    workspace_id: UUID,
    preview_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _member(workspace_id, identity, session)
    row = await session.scalar(
        select(UniversalDestinationPayloadPreview).where(
            UniversalDestinationPayloadPreview.id == preview_id,
            UniversalDestinationPayloadPreview.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Universal destination preview was not found.")
    return {
        **_universal_preview_history_item(row),
        "preview": row.preview_json,
        "notice": (
            "This record is a stored staging preview only. Its target schema was workspace-supplied and "
            "has not been verified against a live provider API. No execution is authorized."
        ),
    }