"""Workspace-owned destination field profiles and payload preview APIs.

Payloads produced here are SyncCore staging contracts only. No provider write
connector is invoked by this module.
"""
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.database import get_db_session
from app.models import (
    DestinationMappingRule,
    DestinationMappingRuleAudit,
    IntegrationConnection,
    SemanticMappingRuleRecord,
    WorkspaceMember,
    WorkspaceSyncEvent,
    WorkspaceSyncPayloadPreview,
    WorkspaceSyncRun,
)
from app.semantic_mapping.rules import TransformOperation
from app.services.credential_resolver import resolve_connection_credentials
from app.services.destination_payloads import (
    CANONICAL_PATHS,
    DESTINATION_CONTRACTS,
    DestinationPayloadError,
    build_destination_payload_preview,
    hash_payload_preview,
)
from app.services.secret_store import SecretStoreError, get_secret_store
from app.services.sync_safety import build_mapping_profile_hash, build_target_snapshot_hash, stable_hash
from app.services.sync_planner import (
    build_product_sync_plan,
    build_workspace_mapping_rules,
    map_product_records,
)
from app.services.workspace_connectors import (
    WorkspaceConnectorError,
    build_workspace_connector,
    fetch_workspace_data,
)

router = APIRouter(
    prefix="/api/v1/workspaces/{workspace_id}/sync",
    tags=["destination-payload-previews"],
)


class DestinationRuleCreate(BaseModel):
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
        if not normalized or normalized.startswith(".") or normalized.endswith(".") or ".." in normalized:
            raise ValueError("A valid non-empty mapping path is required.")
        return normalized


class DestinationRuleApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved: bool
    note: str = Field(default="", max_length=1000)


class PayloadPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=50, ge=1, le=50)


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


def _rule_view(rule: DestinationMappingRule) -> dict[str, Any]:
    return {
        "id": str(rule.id),
        "provider": rule.provider,
        "entity_type": rule.entity_type,
        "canonical_path": rule.canonical_path,
        "target_path": rule.target_path,
        "transforms": rule.transforms_json or [],
        "value_map": rule.value_map_json,
        "approved": rule.approved,
        "approval_status": rule.approval_status,
        "version": rule.version,
        "description": rule.description,
        "created_by": rule.created_by,
        "approved_by": rule.approved_by,
        "approved_at": rule.approved_at.isoformat() if rule.approved_at else None,
        "created_at": rule.created_at.isoformat() if rule.created_at else None,
    }


def _preview_view(preview: WorkspaceSyncPayloadPreview) -> dict[str, Any]:
    return {
        "id": str(preview.id),
        "run_id": str(preview.run_id),
        "target_provider": preview.target_provider,
        "contract_id": preview.contract_id,
        "preview_hash": preview.preview_hash,
        "status": preview.status,
        "candidate_count": preview.candidate_count,
        "ready_count": preview.ready_count,
        "created_by": preview.created_by,
        "created_at": preview.created_at.isoformat() if preview.created_at else None,
        "writes_performed": 0,
        "execution_enabled": False,
    }


def _rows_from_response(response: dict[str, Any]) -> list[dict[str, Any]]:
    data = response.get("data")
    rows = data.get("items") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise WorkspaceConnectorError("Provider response did not contain an item list.")
    return [row for row in rows if isinstance(row, dict)]


def _product_collection(provider: str) -> str:
    """Return the provider-native read collection for canonical Product v1."""
    return "product" if provider == "woocommerce" else "products"


def _sample_complete(provider: str, response: dict[str, Any]) -> bool:
    data = response.get("data") or {}
    if "has_more" in data:
        return not bool(data.get("has_more"))
    if "has_next_page" in data:
        return not bool(data.get("has_next_page"))
    return False


async def _source_rules(workspace_id: UUID, provider: str, session: AsyncSession):
    rows = (await session.scalars(select(SemanticMappingRuleRecord).where(
        SemanticMappingRuleRecord.workspace_id == workspace_id,
        SemanticMappingRuleRecord.provider == provider,
        SemanticMappingRuleRecord.entity_type == "product",
    ).order_by(SemanticMappingRuleRecord.created_at.asc()))).all()
    return build_workspace_mapping_rules(provider, rows)


@router.get("/profiles/{provider}/rules")
async def list_destination_mapping_rules(
    workspace_id: UUID,
    provider: str,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _member(workspace_id, identity, session)
    normalized = provider.strip().lower()
    contract = DESTINATION_CONTRACTS.get(normalized)
    if contract is None:
        raise HTTPException(status_code=422, detail="Destination provider is not supported.")
    rows = (await session.scalars(select(DestinationMappingRule).where(
        DestinationMappingRule.workspace_id == workspace_id,
        DestinationMappingRule.provider == normalized,
        DestinationMappingRule.entity_type == "product",
    ).order_by(DestinationMappingRule.created_at.asc()))).all()
    return {
        "provider": normalized,
        "contract_id": contract["contract_id"],
        "fields": contract["fields"],
        "required_fields": contract["required_fields"],
        "items": [_rule_view(row) for row in rows],
        "count": len(rows),
        "notice": "Rules are inert until approved. They generate staging previews only, not provider API request bodies.",
    }


@router.post("/profiles/{provider}/rules", status_code=201)
async def create_destination_mapping_rule(
    workspace_id: UUID,
    provider: str,
    body: DestinationRuleCreate,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    member = await _member(workspace_id, identity, session)
    _require_admin(member)
    normalized = provider.strip().lower()
    contract = DESTINATION_CONTRACTS.get(normalized)
    if contract is None:
        raise HTTPException(status_code=422, detail="Destination provider is not supported.")
    if body.canonical_path not in CANONICAL_PATHS:
        raise HTTPException(status_code=422, detail="Canonical source path is not part of Product v1.")
    if body.target_path not in contract["fields"]:
        raise HTTPException(status_code=422, detail="Target field is not allowed by the selected destination preview contract.")

    versions = (await session.scalars(select(
        DestinationMappingRule.version
    ).where(
        DestinationMappingRule.workspace_id == workspace_id,
        DestinationMappingRule.provider == normalized,
        DestinationMappingRule.entity_type == "product",
        DestinationMappingRule.target_path == body.target_path,
    ))).all()
    rule = DestinationMappingRule(
        workspace_id=workspace_id,
        provider=normalized,
        entity_type="product",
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
        raise HTTPException(status_code=409, detail="A destination mapping rule with this version already exists.") from None
    return {"rule": _rule_view(rule), "message": "Destination mapping rule created and is pending approval."}


@router.post("/profiles/{provider}/rules/{rule_id}/approval")
async def approve_destination_mapping_rule(
    workspace_id: UUID,
    provider: str,
    rule_id: UUID,
    body: DestinationRuleApproval,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    member = await _member(workspace_id, identity, session)
    _require_admin(member)
    normalized = provider.strip().lower()
    rule = await session.scalar(select(DestinationMappingRule).where(
        DestinationMappingRule.id == rule_id,
        DestinationMappingRule.workspace_id == workspace_id,
        DestinationMappingRule.provider == normalized,
    ))
    if rule is None:
        raise HTTPException(status_code=404, detail="Destination mapping rule not found.")
    previous = bool(rule.approved)
    rule.approved = body.approved
    rule.approval_status = "approved" if body.approved else "rejected"
    rule.approved_by = identity.subject if body.approved else None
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
    return {
        "rule": _rule_view(rule),
        "message": "Destination mapping rule approved." if body.approved else "Destination mapping rule rejected.",
    }


@router.post("/runs/{run_id}/payload-previews", status_code=201)
async def create_destination_payload_previews(
    workspace_id: UUID,
    run_id: UUID,
    body: PayloadPreviewRequest,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Re-read verified workspace connections and generate non-executable payload staging candidates."""
    await _member(workspace_id, identity, session)
    run = await session.scalar(select(WorkspaceSyncRun).where(
        WorkspaceSyncRun.workspace_id == workspace_id,
        WorkspaceSyncRun.id == run_id,
    ))
    if run is None:
        raise HTTPException(status_code=404, detail="Workspace synchronization run was not found.")

    connections = (await session.scalars(select(IntegrationConnection).where(
        IntegrationConnection.workspace_id == workspace_id,
        IntegrationConnection.id.in_([run.source_connection_id, run.target_connection_id]),
    ))).all()
    by_id = {row.id: row for row in connections}
    source_connection = by_id.get(run.source_connection_id)
    target_connection = by_id.get(run.target_connection_id)
    if source_connection is None or target_connection is None:
        raise HTTPException(status_code=404, detail="A connection associated with this run no longer exists.")
    if source_connection.status != "connected" or target_connection.status != "connected":
        raise HTTPException(status_code=409, detail="Both workspace connections must remain verified before payload preview.")

    target_rules = (await session.scalars(select(DestinationMappingRule).where(
        DestinationMappingRule.workspace_id == workspace_id,
        DestinationMappingRule.provider == target_connection.provider,
        DestinationMappingRule.entity_type == "product",
    ).order_by(DestinationMappingRule.created_at.asc()))).all()
    source_rules = await _source_rules(workspace_id, source_connection.provider, session)

    try:
        secret_store = get_secret_store()
        source_credentials = await resolve_connection_credentials(
            workspace_id=workspace_id, connection_id=source_connection.id,
            identity=identity, session=session, secret_store=secret_store,
        )
        target_credentials = await resolve_connection_credentials(
            workspace_id=workspace_id, connection_id=target_connection.id,
            identity=identity, session=session, secret_store=secret_store,
        )
        source_connector = build_workspace_connector(source_connection, source_credentials)
        target_connector = build_workspace_connector(target_connection, target_credentials)
        source_response = await fetch_workspace_data(
            source_connection.provider, source_connector,
            _product_collection(source_connection.provider), limit=body.limit,
        )
        target_response = await fetch_workspace_data(
            target_connection.provider, target_connector,
            _product_collection(target_connection.provider), limit=body.limit,
        )
        source_records = _rows_from_response(source_response)
        target_records = _rows_from_response(target_response)
        target_source_rules = await _source_rules(workspace_id, target_connection.provider, session)
        plan = build_product_sync_plan(
            source_provider=source_connection.provider,
            target_provider=target_connection.provider,
            source_records=source_records,
            target_records=target_records,
            source_rules=source_rules,
            target_rules=target_source_rules,
            source_sample_complete=_sample_complete(source_connection.provider, source_response),
            target_sample_complete=_sample_complete(target_connection.provider, target_response),
        )
        source_mapped = map_product_records(source_connection.provider, source_records, source_rules)
        target_mapped = map_product_records(target_connection.provider, target_records, target_source_rules)
        profile_hash = build_mapping_profile_hash(
            source_provider=source_connection.provider,
            target_provider=target_connection.provider,
            contract_id=DESTINATION_CONTRACTS[target_connection.provider]["contract_id"],
            contract_version=DESTINATION_CONTRACTS[target_connection.provider]["version"],
            source_rules=source_rules,
            target_rules=target_source_rules,
            destination_rules=target_rules,
        )
    except HTTPException:
        raise
    except (WorkspaceConnectorError, SecretStoreError) as exc:
        raise HTTPException(status_code=502, detail=f"Payload preview could not read provider data ({type(exc).__name__}).") from None
    except Exception:
        raise HTTPException(status_code=500, detail="Payload preview could not be generated.") from None

    candidate_items = []
    review_items = []
    ready_count = 0
    skipped_count = 0
    for index, plan_item in enumerate(plan["items"]):
        source_record, source_result, _ = source_mapped[index]
        target_record = None
        target_result = None
        if plan_item["target_record_id"] is not None:
            target_match = next(
                (
                    (raw_record, mapped_result)
                    for raw_record, mapped_result, _ in target_mapped
                    if str(raw_record.get("external_id") or raw_record.get("Product") or raw_record.get("Material") or raw_record.get("id") or "") == str(plan_item["target_record_id"])
                ),
                None,
            )
            if target_match is not None:
                target_record, target_result = target_match
        target_provider_version = None
        if target_record is not None and target_connection.provider == "woocommerce":
            raw_version = target_record.get("date_modified_gmt") or target_record.get("date_modified")
            target_provider_version = raw_version.strip() if isinstance(raw_version, str) else None
        elif target_record is not None and target_connection.provider == "shopify":
            raw_version = target_record.get("updated_at") or target_record.get("updatedAt")
            target_provider_version = raw_version.strip() if isinstance(raw_version, str) else None
        requires_provider_version = target_connection.provider in {"woocommerce", "shopify"}
        eligible = (
            plan_item["identity_status"] == "matched_exact_sku"
            and source_result.status == "ready"
            and target_result is not None
            and target_result.status == "ready"
            and (not requires_provider_version or bool(target_provider_version))
        )
        if not eligible:
            skipped_count += 1
            review_items.append({
                "source_record_id": plan_item["source_record_id"],
                "target_record_id": plan_item["target_record_id"],
                "identity_status": plan_item["identity_status"],
                "candidate_status": "review_required",
                "source_mapping_status": source_result.status,
                "target_mapping_status": target_result.status if target_result is not None else None,
                "issue_codes": sorted(set(
                    plan_item["issue_codes"] + (
                        ["TARGET_PROVIDER_VERSION_UNAVAILABLE"]
                        if requires_provider_version and not target_provider_version
                        else []
                    )
                )),
            })
            continue
        canonical = source_result.canonical.model_dump(mode="python")
        try:
            payload_preview = build_destination_payload_preview(
                provider=target_connection.provider,
                canonical=canonical,
                rules=target_rules,
            )
        except DestinationPayloadError:
            skipped_count += 1
            continue
        if payload_preview["status"] == "ready_for_review":
            ready_count += 1
        if target_result.canonical is None:
            skipped_count += 1
            continue
        candidate_items.append({
            "source_record_id": plan_item["source_record_id"],
            "target_record_id": plan_item["target_record_id"],
            "identity_status": plan_item["identity_status"],
            "action_candidate": "update_candidate",
            "source_snapshot_hash": stable_hash(source_result.canonical.model_dump(mode="json")),
            "target_snapshot_hash": build_target_snapshot_hash(
                provider=target_connection.provider,
                canonical_snapshot=target_result.canonical.model_dump(mode="json"),
                provider_version=target_provider_version,
            ),
            "target_provider_version": target_provider_version,
            "payload_hash": stable_hash(payload_preview.get("payload") or {}),
            "profile_hash": profile_hash,
            "payload_preview": payload_preview,
        })

    status = "ready_for_review" if candidate_items and ready_count == len(candidate_items) else "needs_review"
    preview_body = {
        "run_id": str(run.id),
        "workspace_id": str(workspace_id),
        "target_provider": target_connection.provider,
        "contract_id": DESTINATION_CONTRACTS[target_connection.provider]["contract_id"],
        "profile_hash": profile_hash,
        "source_connection_id": str(source_connection.id),
        "target_connection_id": str(target_connection.id),
        "mode": "payload_preview_only",
        "status": status,
        "source_records_read": len(source_records),
        "target_records_read": len(target_records),
        "candidate_count": len(candidate_items),
        "ready_count": ready_count,
        "skipped_count": skipped_count,
        "items": candidate_items,
        "review_items": review_items,
        "writes_performed": 0,
        "execution_enabled": False,
        "notice": (
            "Payloads are staging-contract previews, not provider API requests. A candidate is not an approval "
            "to write. No provider business records were changed."
        ),
    }
    preview_hash = hash_payload_preview(preview_body)
    preview_row = WorkspaceSyncPayloadPreview(
        workspace_id=workspace_id,
        run_id=run.id,
        target_provider=target_connection.provider,
        contract_id=DESTINATION_CONTRACTS[target_connection.provider]["contract_id"],
        preview_hash=preview_hash,
        status=status,
        candidate_count=len(candidate_items),
        ready_count=ready_count,
        preview_json=preview_body,
        created_by=identity.subject,
    )
    session.add(preview_row)
    session.add(WorkspaceSyncEvent(
        workspace_id=workspace_id,
        run_id=run.id,
        severity="info" if ready_count == len(candidate_items) and candidate_items else "warning",
        event_code="DESTINATION_PAYLOAD_PREVIEW_CREATED",
        message="Destination payload staging preview created; no provider writes were attempted.",
        details_json={
            "preview_hash": preview_hash,
            "target_provider": target_connection.provider,
            "candidate_count": len(candidate_items),
            "ready_count": ready_count,
            "skipped_count": skipped_count,
            "writes_performed": 0,
        },
    ))
    await session.commit()
    await session.refresh(preview_row)
    return {"preview": _preview_view(preview_row), "result": preview_body}


@router.get("/runs/{run_id}/payload-previews/{preview_id}")
async def get_destination_payload_preview(
    workspace_id: UUID,
    run_id: UUID,
    preview_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _member(workspace_id, identity, session)
    row = await session.scalar(select(WorkspaceSyncPayloadPreview).where(
        WorkspaceSyncPayloadPreview.workspace_id == workspace_id,
        WorkspaceSyncPayloadPreview.run_id == run_id,
        WorkspaceSyncPayloadPreview.id == preview_id,
    ))
    if row is None:
        raise HTTPException(status_code=404, detail="Destination payload preview was not found.")
    return {"preview": _preview_view(row), "result": row.preview_json or {}}
