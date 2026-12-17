"""Workspace-authorized resolution of stored connector credentials."""
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthenticatedIdentity
from app.models import IntegrationConnection, WorkspaceMember
from app.services.secret_store import SecretNotFound, SecretStore, SecretStoreError


async def resolve_connection_credentials(
    *,
    workspace_id: UUID,
    connection_id: UUID,
    identity: AuthenticatedIdentity,
    session: AsyncSession,
    secret_store: SecretStore,
) -> dict[str, str]:
    """Resolve credentials only after checking membership and both resource IDs.

    Connector adapters must pass the authenticated identity and workspace from
    the request context. A connection ID alone is never sufficient authority.
    """
    member = await session.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.identity_provider == identity.issuer,
        WorkspaceMember.external_user_id == identity.subject,
        WorkspaceMember.status == "active",
    ))
    if member is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")

    connection = await session.scalar(select(IntegrationConnection).where(
        IntegrationConnection.id == connection_id,
        IntegrationConnection.workspace_id == workspace_id,
    ))
    if connection is None:
        raise HTTPException(status_code=404, detail="Integration connection not found.")
    if not connection.credential_ref:
        raise HTTPException(status_code=409, detail="This connection has no stored credentials.")

    try:
        return await secret_store.get(connection.credential_ref)
    except SecretNotFound:
        raise HTTPException(status_code=409, detail="Stored credentials are unavailable; reconnect this provider.") from None
    except (SecretStoreError, OSError):
        raise HTTPException(status_code=503, detail="Credential storage is temporarily unavailable.") from None
