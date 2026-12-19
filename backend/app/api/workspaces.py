"""Authenticated workspace and integration-connection management APIs."""
import re
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.core.connector_registry import get_connector_registry
from app.database import get_db_session
from app.models import IntegrationConnection, IntegrationCredentialAudit, Workspace, WorkspaceMember
from app.connectors.sap_s4hana import SAPAPIError
from app.connectors.shopify import ShopifyAPIError
from app.services.credential_resolver import resolve_connection_credentials
from app.services.workspace_connectors import (
    WorkspaceConnectorError,
    build_workspace_connector,
    fetch_workspace_data,
    verify_workspace_connector,
)
from app.services.secret_store import SecretStore, SecretStoreError, get_secret_store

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


class ConnectionCredentialsWrite(BaseModel):
    """Secret payload accepted only by the dedicated encrypted credential endpoint."""

    credentials: dict[str, SecretStr] = Field(min_length=1, max_length=20)
    model_config = ConfigDict(extra="forbid")

    @field_validator("credentials")
    @classmethod
    def validate_credentials(cls, value: dict[str, SecretStr]) -> dict[str, SecretStr]:
        total_bytes = 0
        for key, secret in value.items():
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", key):
                raise ValueError("Credential keys must be simple field names.")
            raw = secret.get_secret_value()
            if not raw.strip():
                raise ValueError("Credential values cannot be blank.")
            total_bytes += len(key.encode("utf-8")) + len(raw.encode("utf-8"))
        if total_bytes > 65536:
            raise ValueError("Credential payload cannot exceed 64 KiB.")
        return value


def _require_connection_admin(member: WorkspaceMember) -> None:
    if member.role not in {"owner", "admin"}:
        raise HTTPException(status_code=403, detail="Workspace owner or admin role is required.")


def _configured_secret_store() -> SecretStore:
    try:
        return get_secret_store()
    except SecretStoreError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@router.put("/workspaces/{workspace_id}/connections/{connection_id}/credentials")
async def store_connection_credentials(
    workspace_id: UUID,
    connection_id: UUID,
    body: ConnectionCredentialsWrite,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Store or rotate provider secrets without persisting them in PostgreSQL."""
    member = await _membership(workspace_id, identity, session)
    _require_connection_admin(member)

    connection = await session.scalar(select(IntegrationConnection).where(
        IntegrationConnection.id == connection_id,
        IntegrationConnection.workspace_id == workspace_id,
    ))
    if connection is None:
        raise HTTPException(status_code=404, detail="Integration connection not found.")

    secret_store = _configured_secret_store()
    previous_ref = connection.credential_ref
    # A fresh opaque reference is generated for each write/rotation.
    new_ref = f"synccore://workspaces/{workspace_id}/connections/{connection_id}/{uuid4()}"

    secret_values = {
        key: secret.get_secret_value()
        for key, secret in body.credentials.items()
    }
    try:
        await secret_store.put(new_ref, secret_values)
    except (SecretStoreError, OSError, ValueError):
        raise HTTPException(status_code=503, detail="Credentials could not be stored securely.") from None

    connection.credential_ref = new_ref
    connection.status = "credentials_stored_unverified"
    connection.sync_enabled = False
    connection.last_verified_at = None
    session.add(IntegrationCredentialAudit(
        workspace_id=workspace_id,
        connection_id=connection.id,
        provider=connection.provider,
        action="rotated" if previous_ref else "stored",
        actor_id=identity.subject,
    ))
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        try:
            await secret_store.delete(new_ref)
        except Exception:
            pass
        raise HTTPException(status_code=500, detail="Connection credential metadata could not be saved.") from None

    if previous_ref:
        try:
            await secret_store.delete(previous_ref)
        except (SecretStoreError, OSError):
            # The database now references only the replacement. A stale encrypted
            # orphan is inaccessible through SyncCore and can be removed by maintenance.
            pass

    return {
        "connection_id": str(connection.id),
        "provider": connection.provider,
        "status": connection.status,
        "credential_configured": True,
        "credential_verified": False,
        "sync_enabled": False,
        "message": "Credentials are encrypted and stored. Provider verification is a separate step.",
    }


@router.delete("/workspaces/{workspace_id}/connections/{connection_id}/credentials")
async def revoke_connection_credentials(
    workspace_id: UUID,
    connection_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Disconnect stored credentials and disable synchronization for the connection."""
    member = await _membership(workspace_id, identity, session)
    _require_connection_admin(member)

    connection = await session.scalar(select(IntegrationConnection).where(
        IntegrationConnection.id == connection_id,
        IntegrationConnection.workspace_id == workspace_id,
    ))
    if connection is None:
        raise HTTPException(status_code=404, detail="Integration connection not found.")
    if not connection.credential_ref:
        return {
            "connection_id": str(connection.id),
            "credential_configured": False,
            "sync_enabled": False,
            "message": "No stored credentials were present.",
        }

    previous_ref = connection.credential_ref
    connection.credential_ref = None
    connection.status = "pending"
    connection.sync_enabled = False
    connection.last_verified_at = None
    session.add(IntegrationCredentialAudit(
        workspace_id=workspace_id,
        connection_id=connection.id,
        provider=connection.provider,
        action="revoked",
        actor_id=identity.subject,
    ))
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise HTTPException(status_code=500, detail="Credential revocation could not be saved.") from None

    secret_deleted = False
    try:
        secret_store = _configured_secret_store()
        await secret_store.delete(previous_ref)
        secret_deleted = True
    except (HTTPException, SecretStoreError, OSError):
        # The reference has already been removed from PostgreSQL, so it cannot be
        # resolved by SyncCore even when secure-store cleanup is temporarily unavailable.
        pass

    return {
        "connection_id": str(connection.id),
        "credential_configured": False,
        "sync_enabled": False,
        "secret_deleted": secret_deleted,
        "cleanup_pending": not secret_deleted,
        "message": "Stored credentials were revoked and synchronization remains disabled.",
    }


@router.post("/workspaces/{workspace_id}/connections/{connection_id}/verify")
async def verify_workspace_connection(
    workspace_id: UUID,
    connection_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Verify this connection with its own workspace-scoped credentials.

    Verification is limited to provider identity/read-only calls. It never
    enables synchronization or performs a business-record write.
    """
    member = await _membership(workspace_id, identity, session)
    _require_connection_admin(member)
    connection = await session.scalar(select(IntegrationConnection).where(
        IntegrationConnection.id == connection_id,
        IntegrationConnection.workspace_id == workspace_id,
    ))
    if connection is None:
        raise HTTPException(status_code=404, detail="Integration connection not found.")

    credentials = await resolve_connection_credentials(
        workspace_id=workspace_id,
        connection_id=connection_id,
        identity=identity,
        session=session,
        secret_store=_configured_secret_store(),
    )
    try:
        connector = build_workspace_connector(connection, credentials)
    except WorkspaceConnectorError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    try:
        result = await verify_workspace_connector(connection.provider, connector)
    except (ShopifyAPIError, SAPAPIError, WorkspaceConnectorError) as exc:
        result = {
            "connected": False,
            "account_name": None,
            "account_id": None,
            "granted_scopes": [],
            "message": str(exc),
        }

    verified = bool(result.get("connected"))
    connection.status = "connected" if verified else "connection_failed"
    connection.last_verified_at = datetime.now(timezone.utc) if verified else None
    connection.granted_scopes_json = list(result.get("granted_scopes") or [])
    connection.sync_enabled = False
    session.add(IntegrationCredentialAudit(
        workspace_id=workspace_id,
        connection_id=connection.id,
        provider=connection.provider,
        action="verified" if verified else "verification_failed",
        actor_id=identity.subject,
    ))
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise HTTPException(status_code=500, detail="Connection verification result could not be saved.") from None

    return {
        "connection_id": str(connection.id),
        "provider": connection.provider,
        "connected": verified,
        "status": connection.status,
        "account_name": result.get("account_name"),
        "account_id": result.get("account_id"),
        "granted_scopes": connection.granted_scopes_json,
        "last_verified_at": connection.last_verified_at,
        "sync_enabled": False,
        "read_only": True,
        "message": result.get("message") or (
            "Connection verified." if verified else "Provider verification failed."
        ),
    }


@router.get("/workspaces/{workspace_id}/connections/{connection_id}/data/{entity_type}")
async def read_workspace_connection_data(
    workspace_id: UUID,
    connection_id: UUID,
    entity_type: str,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=500),
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Read a bounded data page through the selected workspace connection."""
    await _membership(workspace_id, identity, session)
    connection = await session.scalar(select(IntegrationConnection).where(
        IntegrationConnection.id == connection_id,
        IntegrationConnection.workspace_id == workspace_id,
    ))
    if connection is None:
        raise HTTPException(status_code=404, detail="Integration connection not found.")
    if connection.status != "connected":
        raise HTTPException(status_code=409, detail="Verify this connection successfully before reading provider data.")
    if cursor and (connection.provider != "shopify" or entity_type != "products"):
        raise HTTPException(status_code=422, detail="Cursor pagination is currently supported only for Shopify products.")

    credentials = await resolve_connection_credentials(
        workspace_id=workspace_id,
        connection_id=connection_id,
        identity=identity,
        session=session,
        secret_store=_configured_secret_store(),
    )
    try:
        connector = build_workspace_connector(connection, credentials)
        return await fetch_workspace_data(
            connection.provider, connector, entity_type, limit=limit, cursor=cursor
        )
    except WorkspaceConnectorError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except (ShopifyAPIError, SAPAPIError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None

[executed on device: DESKTOP-4C8LBMF (268e89c4-fa17-4b03-959e-10daa79d4576)]
