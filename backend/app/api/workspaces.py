"""Authenticated workspace and integration-connection management APIs."""
import json
import re
from urllib.parse import urlsplit
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.connectors.generic_rest import GenericRestError, validate_generic_rest_configuration
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.core.connector_contracts import ConnectorEventEnvelope, SchemaDiscoveryConnector
from app.core.connector_registry import get_connector_registry
from app.database import get_db_session
from app.models import (
    IntegrationConnection,
    IntegrationCredentialAudit,
    IntegrationEvent,
    SemanticSchemaSnapshot,
    Workspace,
    WorkspaceMember,
)
from app.connectors.woocommerce_workspace import WooCommerceError, validate_woocommerce_base_url
from app.connectors.erpnext_workspace import ERPNextError, validate_erpnext_base_url
from app.connectors.hubspot_workspace import HubSpotError, validate_hubspot_portal_id
from app.connectors.salesforce_workspace import SalesforceError, validate_salesforce_instance_url
from app.services.credential_resolver import resolve_connection_credentials
from app.services.event_bus import event_kind
from app.services.event_outbox import enqueue_event
from app.services.secret_store import SecretNotFound, SecretStore, SecretStoreError, get_secret_store
from app.services.workspace_connectors import (
    WorkspaceConnectorError,
    build_workspace_connector,
    fetch_workspace_data,
    get_workspace_connector_registry,
    verify_workspace_connector,
)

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
                    # oauth_token_path is a public endpoint path, not a bearer/access token.
                    if normalized_key != "oauthtokenpath" and any(part in normalized_key for part in forbidden):
                        raise ValueError(
                            "Credentials and secrets must never be stored in connection configuration."
                        )
                    inspect(nested)
            elif isinstance(item, list):
                for nested in item:
                    inspect(nested)

        inspect(value)
        return value


class ConnectorEventCreate(BaseModel):
    """Normalized provider event accepted only inside an authenticated workspace."""

    event_id: str = Field(min_length=1, max_length=512)
    entity_type: str = Field(min_length=2, max_length=40, pattern=r"^[a-z][a-z0-9_.-]{0,39}$")
    external_record_id: str = Field(min_length=1, max_length=255)
    event_type: str = Field(min_length=3, max_length=80, pattern=r"^[a-z][a-z0-9_.-]{1,79}$")
    payload: dict[str, Any]
    source_version: str | None = Field(default=None, max_length=255)
    schema_version: str = Field(default="1", min_length=1, max_length=64)
    occurred_at: datetime | None = None
    trace_id: str | None = Field(default=None, max_length=100)
    model_config = ConfigDict(extra="forbid")

    @field_validator("occurred_at")
    @classmethod
    def require_aware_occurred_at(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("occurred_at must include a timezone.")
        return value

    @field_validator("payload")
    @classmethod
    def bound_event_payload(cls, value: dict[str, Any]) -> dict[str, Any]:
        try:
            encoded = json.dumps(value, allow_nan=False, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError):
            raise ValueError("Event payload must contain JSON-compatible values only.") from None
        if len(encoded) > 1024 * 1024:
            raise ValueError("Event payload cannot exceed 1 MiB.")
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
    if (
        definition.implementation_status not in {"implemented", "read_only"}
        or not definition.multi_account_ready
        or definition.account_mode != "workspace_connection"
    ):
        raise HTTPException(
            status_code=409,
            detail=(
                "This connector is catalogued but does not yet have a verified, "
                "workspace-isolated adapter for connection management."
            ),
        )
    if body.provider == "woocommerce":
        try:
            _, expected_host = validate_woocommerce_base_url(body.configuration.get("base_url"))
        except WooCommerceError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if body.external_account_id.strip().lower() != expected_host:
            raise HTTPException(
                status_code=422,
                detail="WooCommerce external_account_id must match the store base_url hostname.",
            )
        if body.auth_type not in {None, "consumer_key_secret"}:
            raise HTTPException(
                status_code=422,
                detail="WooCommerce authentication must use its consumer key and secret.",
            )
    if body.provider == "erpnext":
        try:
            _, expected_host = validate_erpnext_base_url(body.configuration.get("base_url"))
        except ERPNextError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if body.external_account_id.strip().lower() != expected_host:
            raise HTTPException(
                status_code=422,
                detail="ERPNext external_account_id must match the site base_url hostname.",
            )
        if body.auth_type not in {None, "api_key_secret"}:
            raise HTTPException(
                status_code=422,
                detail="ERPNext authentication must use an API key and API secret.",
            )
    if body.provider == "hubspot":
        try:
            validate_hubspot_portal_id(body.external_account_id)
        except HubSpotError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if body.auth_type not in {None, "private_app_token"}:
            raise HTTPException(
                status_code=422,
                detail="HubSpot authentication must use a private-app access token.",
            )
    if body.provider == "salesforce":
        try:
            _, expected_host = validate_salesforce_instance_url(body.configuration.get("instance_url"))
        except SalesforceError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if body.external_account_id.strip().lower() != expected_host:
            raise HTTPException(
                status_code=422,
                detail="Salesforce external_account_id must match the instance_url hostname.",
            )
        if body.auth_type not in {None, "access_token"}:
            raise HTTPException(
                status_code=422,
                detail="Salesforce authentication must use a pre-issued OAuth access token.",
            )
    if body.provider == "generic_rest":
        try:
            base_url, endpoints, response_key = validate_generic_rest_configuration(
                body.configuration,
                get_settings().generic_rest_allowed_hosts_csv,
            )
        except GenericRestError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        expected_host = (urlsplit(base_url).hostname or "").lower()
        if body.external_account_id.strip().lower() != expected_host:
            raise HTTPException(
                status_code=422,
                detail="Generic REST external_account_id must match the allowlisted API hostname.",
            )
        if body.auth_type not in {"bearer", "api_key_header", "basic", "oauth2_client_credentials"}:
            raise HTTPException(status_code=422, detail="Select a supported generic REST authentication method.")
        if body.configuration.get("auth_type") != body.auth_type:
            raise HTTPException(status_code=422, detail="Generic REST authentication configuration does not match auth_type.")
    try:
        plugin_manifest = get_workspace_connector_registry().get_manifest(body.provider)
    except ValueError:
        raise HTTPException(
            status_code=409,
            detail="This provider has no registered workspace connector plugin. Check operator connector configuration.",
        ) from None
    if not plugin_manifest.multi_account_safe or "read" not in plugin_manifest.capabilities:
        raise HTTPException(
            status_code=409,
            detail="This provider plugin has not passed workspace isolation and read-capability admission.",
        )
    connection = IntegrationConnection(workspace_id=workspace_id, provider=body.provider,
        external_account_id=body.external_account_id.strip(),
        display_name=body.display_name.strip() if body.display_name else None,
        auth_type=body.auth_type, configuration_json=body.configuration,
        credential_ref=None, status="pending", sync_enabled=False,
        created_by_user_id=identity.subject,
        capabilities_json={"implementation_status": definition.implementation_status,
            "supported_entities": list(definition.supported_entities),
            "supported_operations": list(definition.supported_operations),
            "multi_account_ready": definition.multi_account_ready,
            "sdk_manifest_version": plugin_manifest.version,
            "sdk_entities": list(plugin_manifest.entities),
            "sdk_capabilities": list(plugin_manifest.capabilities)})
    session.add(connection)
    try:
        await session.commit()
        await session.refresh(connection)
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="This provider account is already registered in this workspace.") from None
    return {"id": str(connection.id), "workspace_id": str(connection.workspace_id),
        "provider": connection.provider, "external_account_id": connection.external_account_id,
        "display_name": connection.display_name, "auth_type": connection.auth_type,
        "status": connection.status, "sync_enabled": connection.sync_enabled,
        "credential_configured": False,
        "configured_entities": sorted((connection.configuration_json or {}).get("entities", {}).keys()) if connection.provider == "generic_rest" else [],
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
        "auth_type": row.auth_type, "status": row.status, "sync_enabled": row.sync_enabled,
        "credential_configured": bool(row.credential_ref),
        "configured_entities": sorted((row.configuration_json or {}).get("entities", {}).keys()) if row.provider == "generic_rest" else [],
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


@router.post(
    "/workspaces/{workspace_id}/connections/{connection_id}/events",
    status_code=202,
)
async def ingest_workspace_connector_event(
    workspace_id: UUID,
    connection_id: UUID,
    body: ConnectorEventCreate,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Persist and dispatch a normalized provider event with tenant-scoped identity.

    This is an authenticated ingestion API for trusted connector adapters or
    workspace operators. It is not a public webhook endpoint and does not
    replace provider-specific webhook signature verification.
    """
    await _membership(workspace_id, identity, session)
    connection = await session.scalar(select(IntegrationConnection).where(
        IntegrationConnection.id == connection_id,
        IntegrationConnection.workspace_id == workspace_id,
    ))
    if connection is None:
        raise HTTPException(status_code=404, detail="Integration connection not found.")
    if connection.status != "connected":
        raise HTTPException(
            status_code=409,
            detail="Verify the workspace connection before accepting its events.",
        )
    if not body.event_type.startswith(body.entity_type + "."):
        raise HTTPException(
            status_code=422,
            detail="Event type must begin with the declared entity_type.",
        )

    try:
        envelope = ConnectorEventEnvelope(
            event_id=body.event_id,
            workspace_id=workspace_id,
            connection_id=connection_id,
            provider=connection.provider,
            entity_type=body.entity_type,
            external_record_id=body.external_record_id,
            event_type=body.event_type,
            payload=body.payload,
            source_version=body.source_version,
            schema_version=body.schema_version,
            occurred_at=body.occurred_at,
            trace_id=body.trace_id,
        )
        normalized = envelope.to_dict()
        route_kind = event_kind(normalized)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    event_key = f"workspace:{envelope.idempotency_key}"
    normalized["source"] = connection.provider
    normalized["_synccore_event_key"] = event_key

    existing = await session.scalar(select(IntegrationEvent).where(
        IntegrationEvent.idempotency_key == envelope.idempotency_key,
    ))
    if existing is not None:
        existing_payload = existing.payload or {}
        if (
            existing_payload.get("payload") != body.payload
            or existing.event_type != body.event_type
            or existing.connection_id != connection_id
        ):
            raise HTTPException(
                status_code=409,
                detail="The provider reused an event identity with different event content.",
            )
        return {
            "accepted": True,
            "duplicate": True,
            "event_record_id": str(existing.id),
            "event_key": existing.event_key,
            "status": existing.status,
        }

    row = IntegrationEvent(
        event_key=event_key,
        event_type=body.event_type,
        source=connection.provider,
        entity_id=body.external_record_id,
        payload=normalized,
        status="queued",
        workspace_id=workspace_id,
        connection_id=connection_id,
        provider=connection.provider,
        entity_type=body.entity_type,
        external_record_id=body.external_record_id,
        source_version=body.source_version,
        schema_version=body.schema_version,
        idempotency_key=envelope.idempotency_key,
        trace_id=body.trace_id,
        occurred_at=body.occurred_at,
    )
    session.add(row)
    enqueue_event(session, normalized, kind=route_kind, event_key=event_key)
    try:
        await session.commit()
        await session.refresh(row)
    except IntegrityError:
        await session.rollback()
        duplicate = await session.scalar(select(IntegrationEvent).where(
            IntegrationEvent.idempotency_key == envelope.idempotency_key,
        ))
        if duplicate is None:
            raise HTTPException(
                status_code=503,
                detail="Event delivery could not be persisted; retry with the same event identity.",
            ) from None
        return {
            "accepted": True,
            "duplicate": True,
            "event_record_id": str(duplicate.id),
            "event_key": duplicate.event_key,
            "status": duplicate.status,
        }
    return {
        "accepted": True,
        "duplicate": False,
        "delivery": "durably_queued_for_publish",
        "event_record_id": str(row.id),
        "event_key": row.event_key,
        "idempotency_key": row.idempotency_key,
        "route": route_kind,
        "status": row.status,
    }


@router.get("/workspaces/{workspace_id}/events")
async def list_workspace_connector_events(
    workspace_id: UUID,
    limit: int = Query(default=100, ge=1, le=250),
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Return event metadata only for the caller's active workspace membership."""
    await _membership(workspace_id, identity, session)
    rows = await session.scalars(
        select(IntegrationEvent)
        .where(IntegrationEvent.workspace_id == workspace_id)
        .order_by(IntegrationEvent.received_at.desc())
        .limit(limit)
    )
    return {
        "items": [
            {
                "id": str(row.id),
                "event_key": row.event_key,
                "provider": row.provider,
                "connection_id": str(row.connection_id) if row.connection_id else None,
                "entity_type": row.entity_type,
                "external_record_id": row.external_record_id,
                "event_type": row.event_type,
                "status": row.status,
                "attempts": row.attempts,
                "last_error": row.last_error,
                "trace_id": row.trace_id,
                "received_at": row.received_at,
                "processed_at": row.processed_at,
                "recovered_at": row.recovered_at,
            }
            for row in rows
        ]
    }


@router.post("/workspaces/{workspace_id}/events/{event_id}/retry", status_code=202)
async def retry_workspace_connector_event(
    workspace_id: UUID,
    event_id: UUID,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Operator recovery for a failed event, constrained to its owning workspace."""
    member = await _membership(workspace_id, identity, session)
    _require_connection_admin(member)
    row = await session.scalar(select(IntegrationEvent).where(
        IntegrationEvent.id == event_id,
        IntegrationEvent.workspace_id == workspace_id,
    ))
    if row is None:
        raise HTTPException(status_code=404, detail="Workspace event not found.")
    if row.status not in {"dead_letter", "publish_failed"}:
        raise HTTPException(
            status_code=409,
            detail="Only dead-lettered or failed-publish workspace events can be recovered.",
        )
    connection = await session.scalar(select(IntegrationConnection).where(
        IntegrationConnection.id == row.connection_id,
        IntegrationConnection.workspace_id == workspace_id,
        IntegrationConnection.status == "connected",
    ))
    if connection is None:
        raise HTTPException(
            status_code=409,
            detail="The source connection is no longer verified; verify it before event recovery.",
        )
    payload = dict(row.payload or {})
    try:
        kind = event_kind(payload)
        enqueue_event(session, payload, kind=kind, event_key=row.event_key)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    row.status = "queued"
    row.last_error = None
    row.recovered_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(row)
    return {
        "accepted": True,
        "delivery": "durably_queued_for_publish",
        "event_record_id": str(row.id),
        "event_key": row.event_key,
        "status": row.status,
    }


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
    if connection.provider in {"woocommerce", "hubspot"} and "webhook_secret" not in secret_values and previous_ref:
        # The webhook secret is optional on first setup. On later credential
        # rotations, preserve it unless an explicit replacement is supplied.
        try:
            previous_values = await secret_store.get(previous_ref)
        except SecretNotFound:
            previous_values = {}
        except (SecretStoreError, OSError, ValueError):
            raise HTTPException(
                status_code=503,
                detail=f"Existing {connection.provider} credentials could not be read safely for rotation.",
            ) from None
        if previous_values.get("webhook_secret"):
            secret_values["webhook_secret"] = previous_values["webhook_secret"]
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
    except WorkspaceConnectorError as exc:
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
    cursor_supported = (
(connection.provider == "woocommerce" and entity_type in {"product", "products", "order", "orders"})
        or (connection.provider == "erpnext" and entity_type in {
            "product", "contact", "company", "customer", "supplier", "address",
            "location", "warehouse", "inventory_balance", "sales_order",
            "purchase_order", "shipment", "invoice", "payment", "employee",
        })
        or (connection.provider == "hubspot" and entity_type in {"contact", "company"})
        or (connection.provider == "salesforce" and entity_type in {"contact", "company"})
    )
    if cursor and not cursor_supported:
        raise HTTPException(status_code=422, detail="Cursor pagination is not supported for this provider/entity combination.")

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


@router.post(
    "/workspaces/{workspace_id}/connections/{connection_id}/schemas/{entity_type}/discover",
    status_code=201,
)
async def discover_workspace_connection_schema(
    workspace_id: UUID,
    connection_id: UUID,
    entity_type: str,
    identity: AuthenticatedIdentity = Depends(get_current_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Inspect verified workspace providers and persist schema metadata only."""
    await _membership(workspace_id, identity, session)
    connection = await session.scalar(
        select(IntegrationConnection).where(
            IntegrationConnection.id == connection_id,
            IntegrationConnection.workspace_id == workspace_id,
        )
    )
    if connection is None:
        raise HTTPException(status_code=404, detail="Integration connection not found.")
    if connection.provider not in {"generic_rest", "woocommerce", "erpnext", "hubspot", "salesforce"}:
        raise HTTPException(
            status_code=409,
            detail="Workspace schema discovery currently supports Generic REST, WooCommerce, ERPNext, HubSpot and Salesforce connections.",
        )
    if connection.status != "connected":
        raise HTTPException(
            status_code=409,
            detail="Verify this connection successfully before schema discovery.",
        )
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", entity_type):
        raise HTTPException(status_code=422, detail="Entity type must be a configured lowercase entity key.")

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
    if not isinstance(connector, SchemaDiscoveryConnector):
        raise HTTPException(
            status_code=409,
            detail="The selected connector does not implement the schema-discovery capability.",
        )

    try:
        schema = await connector.discover_schema(entity_type, connector.context)
    except (GenericRestError, WooCommerceError, ERPNextError, HubSpotError, SalesforceError, WorkspaceConnectorError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None

    required = {"schema_version", "schema_hash", "field_count", "sample_count", "fields"}
    if not isinstance(schema, dict) or not required.issubset(schema):
        raise HTTPException(status_code=502, detail="Connector returned an invalid schema-discovery result.")
    fields = schema.get("fields")
    if not isinstance(fields, list) or len(fields) > 2000:
        raise HTTPException(status_code=502, detail="Connector schema field list is invalid or exceeds the supported limit.")

    snapshot = SemanticSchemaSnapshot(
        workspace_id=workspace_id,
        integration_connection_id=connection.id,
        provider=connection.provider,
        entity_type=entity_type,
        schema_version=str(schema["schema_version"])[:64],
        schema_hash=str(schema["schema_hash"])[:64],
        field_count=int(schema["field_count"]),
        sample_count=int(schema["sample_count"]),
        schema_json={
            "schema_format": schema.get("schema_format", "synccore-observed-json-shape-v1"),
            "fields": fields,
            "notice": schema.get("notice", "Sample values are not retained."),
            "sample_values_persisted": False,
            "pagination_mode": schema.get("pagination_mode", "limit_offset"),
        },
        source_metadata_json={
            "connection_id": str(connection.id),
            "account_host": connection.external_account_id,
            "mode": "read_only",
            "sample_values_persisted": False,
        },
        discovered_by=identity.subject,
    )
    session.add(snapshot)
    try:
        await session.commit()
        await session.refresh(snapshot)
    except Exception:
        await session.rollback()
        raise HTTPException(
            status_code=503,
            detail="Schema was discovered, but its sanitized snapshot could not be persisted.",
        ) from None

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
        "discovered_at": snapshot.discovered_at,
        "notice": "Only field names, observed types and structural metadata were stored. Sample business values and credentials were not persisted.",
    }