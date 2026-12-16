[Reading 188 lines from start (total: 188 lines, 0 remaining)]

"""Authenticated workspace and integration-connection management APIs."""
import re
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.core.connector_registry import get_connector_registry
from app.database import get_db_session
from app.models import IntegrationConnection, Workspace, WorkspaceMember

router = APIRouter(prefix="/api/v1", tags=["workspaces"])


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    slug: str = Field(min_length=2, max_length=100, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Workspace name must contain at least two non-space characters.")
        return cleaned


class ConnectionCreate(BaseModel):
    provider: str = Field(min_length=2, max_length=60)
    external_account_id: str = Field(min_length=1, max_length=255)
    display_name: str | None = Field(default=None, max_length=255)
    auth_type: str | None = Field(default=None, max_length=80)
    configuration: dict[str, Any] = Field(default_factory=dict)
    model_config = ConfigDict(extra="forbid")

    @field_validator("provider")
    @classmethod
    def normalize_provider(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,59}", normalized):
            raise ValueError("Provider must be a lowercase connector key.")
        return normalized

    @field_validator("external_account_id")
    @classmethod
    def normalize_external_account_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("External account ID cannot be blank.")
        return cleaned

    @field_validator("display_name")
    @classmethod
    def normalize_display_name(cls, value: str | None) -> str | None:
        cleaned = value.strip() if value else None
        return cleaned or None

    @field_validator("configuration")
    @classmethod
    def reject_secrets(cls, value: dict[str, Any]) -> dict[str, Any]:
        # Normalize key spelling so snake_case, camelCase, kebab-case and
        # header-style names are checked consistently.
        forbidden = (
            "token", "secret", "password", "apikey", "credential",
            "privatekey", "authorization", "bearer", "accesskey",
            "signingkey",
        )

        def inspect(item: Any) -> None:
            if isinstance(item, dict):
                for key, nested in item.items():
                    normalized_key = re.sub(r"[^a-z0-9]", "", str(key).lower())
                    if any(part in normalized_key for part in forbidden):
                        raise ValueError(
                            "Credentials and secrets must never be stored in connection configuration."
                        )
                    inspect(nested)
            elif isinstance(item, list):
                for nested in item:
                    inspect(nested)

        inspect(value)
        return value


def _workspace_payload(workspace: Workspace, role: str) -> dict[str, Any]:
    return {"id": str(workspace.id), "name": workspace.name, "slug": workspace.slug,
            "status": workspace.status, "role": role, "created_at": workspace.created_at}


async def _membership(workspace_id: UUID, identity: AuthenticatedIdentity,
                      session: AsyncSession) -> WorkspaceMember:
    member = await session.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.identity_provider == identity.issuer,
        WorkspaceMember.external_user_id == identity.subject,
        WorkspaceMember.status == "active"))
    if member is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    return member


@router.post("/workspaces", status_code=201)
async def create_workspace(body: WorkspaceCreate,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session)) -> dict[str, Any]:
    workspace = Workspace(name=body.name.strip(), slug=body.slug)
    session.add(workspace)
    try:
        await session.flush()
        session.add(WorkspaceMember(workspace_id=workspace.id,
            identity_provider=identity.issuer, external_user_id=identity.subject,
            role="owner", status="active"))
        await session.commit()
        await session.refresh(workspace)
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="A workspace with this slug already exists.") from None
    return _workspace_payload(workspace, "owner")


@router.get("/workspaces")
async def list_workspaces(identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session)) -> dict[str, Any]:
    rows = await session.execute(select(Workspace, WorkspaceMember.role)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.identity_provider == identity.issuer,
            WorkspaceMember.external_user_id == identity.subject,
            WorkspaceMember.status == "active", Workspace.status == "active")
        .order_by(Workspace.created_at.asc()))
    return {"items": [_workspace_payload(workspace, role) for workspace, role in rows.all()]}


@router.post("/workspaces/{workspace_id}/connections", status_code=201)
async def create_connection(workspace_id: UUID, body: ConnectionCreate,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session)) -> dict[str, Any]:
    member = await _membership(workspace_id, identity, session)
    if member.role not in {"owner", "admin"}:
        raise HTTPException(status_code=403, detail="Workspace owner or admin role is required.")
    try:
        definition = get_connector_registry().get(body.provider)
    except KeyError:
        raise HTTPException(status_code=422, detail="Unknown connector provider.") from None
    if definition.implementation_status == "planned":
        raise HTTPException(status_code=409, detail="This connector is catalogued but has no working adapter yet.")
    connection = IntegrationConnection(workspace_id=workspace_id, provider=body.provider,
        external_account_id=body.external_account_id.strip(),
        display_name=body.display_name.strip() if body.display_name else None,
        auth_type=body.auth_type, configuration_json=body.configuration,
        credential_ref=None, status="pending", sync_enabled=False,
        created_by_user_id=identity.subject,
        capabilities_json={"implementation_status": definition.implementation_status,
            "supported_entities": list(definition.supported_entities),
            "supported_operations": list(definition.supported_operations),
            "multi_account_ready": definition.multi_account_ready})
    session.add(connection)
    try:
        await session.commit()
        await session.refresh(connection)
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="This provider account is already registered in this workspace.") from None
    return {"id": str(connection.id), "workspace_id": str(connection.workspace_id),
        "provider": connection.provider, "external_account_id": connection.external_account_id,
        "display_name": connection.display_name, "status": connection.status,
        "sync_enabled": connection.sync_enabled, "credential_configured": False,
        "capabilities": connection.capabilities_json, "created_at": connection.created_at}


@router.get("/workspaces/{workspace_id}/connections")
async def list_connections(workspace_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session)) -> dict[str, Any]:
    await _membership(workspace_id, identity, session)
    rows = await session.scalars(select(IntegrationConnection)
        .where(IntegrationConnection.workspace_id == workspace_id)
        .order_by(IntegrationConnection.created_at.asc()))
    return {"items": [{"id": str(row.id), "provider": row.provider,
        "external_account_id": row.external_account_id, "display_name": row.display_name,
        "status": row.status, "sync_enabled": row.sync_enabled,
        "credential_configured": bool(row.credential_ref),
        "capabilities": row.capabilities_json, "created_at": row.created_at} for row in rows]}
