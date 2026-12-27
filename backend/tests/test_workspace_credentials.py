import pytest
import httpx
from fastapi import FastAPI, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import workspaces as workspace_api
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.core.errors import install_safe_validation_error_handler
from app.models import (
    Base,
    IntegrationConnection,
    IntegrationCredentialAudit,
    Workspace,
    WorkspaceMember,
)
from app.services.credential_resolver import resolve_connection_credentials
from app.services.secret_store import (
    EncryptedFileSecretStore,
    InMemorySecretStore,
    SecretNotFound,
    SecretStoreError,
    decode_encryption_key,
)


@pytest.mark.asyncio
async def test_encrypted_file_store_round_trip_and_authentication(tmp_path):
    key = bytes(range(32))
    store = EncryptedFileSecretStore(tmp_path / "connector-secrets", key)
    reference = "synccore://workspace/connection/version-1"
    secret_values = {
        "access_token": "very-private-access-token",
        "refresh_token": "very-private-refresh-token",
    }

    await store.put(reference, secret_values)
    stored_files = list((tmp_path / "connector-secrets").glob("*.secret"))
    assert len(stored_files) == 1
    raw_file = stored_files[0].read_bytes()
    assert b"very-private-access-token" not in raw_file
    assert b"very-private-refresh-token" not in raw_file
    assert await store.get(reference) == secret_values

    wrong_key_store = EncryptedFileSecretStore(tmp_path / "connector-secrets", bytes(reversed(range(32))))
    with pytest.raises(SecretStoreError):
        await wrong_key_store.get(reference)

    await store.delete(reference)
    with pytest.raises(SecretNotFound):
        await store.get(reference)


def test_encryption_key_requires_base64_encoded_32_bytes():
    import base64

    valid = base64.b64encode(bytes(range(32))).decode("ascii")
    assert decode_encryption_key(valid) == bytes(range(32))
    with pytest.raises(ValueError):
        decode_encryption_key("not-a-valid-key")
    with pytest.raises(ValueError):
        decode_encryption_key(base64.b64encode(b"too-short").decode("ascii"))


@pytest.mark.asyncio
async def test_workspace_credential_lifecycle_isolated_and_admin_only(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        workspace_a = Workspace(name="Agency Alpha", slug="agency-alpha")
        workspace_b = Workspace(name="Agency Beta", slug="agency-beta")
        session.add_all([workspace_a, workspace_b])
        await session.flush()
        connection_a = IntegrationConnection(
            workspace_id=workspace_a.id,
            provider="generic_rest",
            external_account_id="shared-shop-id",
            display_name="Alpha REST API",
            status="pending",
            sync_enabled=False,
        )
        connection_b = IntegrationConnection(
            workspace_id=workspace_b.id,
            provider="generic_rest",
            external_account_id="shared-shop-id",
            display_name="Beta REST API",
            status="pending",
            sync_enabled=False,
        )
        session.add_all([
            connection_a,
            connection_b,
            WorkspaceMember(
                workspace_id=workspace_a.id, identity_provider="test-issuer",
                external_user_id="owner-a", role="owner", status="active",
            ),
            WorkspaceMember(
                workspace_id=workspace_a.id, identity_provider="test-issuer",
                external_user_id="member-a", role="member", status="active",
            ),
            WorkspaceMember(
                workspace_id=workspace_b.id, identity_provider="test-issuer",
                external_user_id="owner-b", role="owner", status="active",
            ),
        ])
        await session.commit()
        workspace_a_id = workspace_a.id
        workspace_b_id = workspace_b.id
        connection_a_id = connection_a.id
        connection_b_id = connection_b.id

    identity_state = {"identity": AuthenticatedIdentity(subject="owner-a", issuer="test-issuer")}
    secret_store = InMemorySecretStore()

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return identity_state["identity"]

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(workspace_api.router)
    app.dependency_overrides[workspace_api.get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity
    monkeypatch.setattr(workspace_api, "get_secret_store", lambda: secret_store)

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            url_a = (
                f"/api/v1/workspaces/{workspace_a_id}/connections/"
                f"{connection_a_id}/credentials"
            )
            first_values = {
                "access_token": "alpha-private-access-token",
                "refresh_token": "alpha-private-refresh-token",
            }

            invalid = await client.put(
                url_a,
                json={"credentials": {"bad field": "validation-secret-must-not-leak"}},
            )
            assert invalid.status_code == 422
            assert "validation-secret-must-not-leak" not in invalid.text

            stored = await client.put(url_a, json={"credentials": first_values})
            assert stored.status_code == 200, stored.text
            assert stored.json()["credential_configured"] is True
            assert stored.json()["credential_verified"] is False
            assert stored.json()["sync_enabled"] is False
            assert "alpha-private-access-token" not in stored.text
            assert "alpha-private-refresh-token" not in stored.text

            async with session_factory() as session:
                stored_connection = await session.get(IntegrationConnection, connection_a_id)
                first_ref = stored_connection.credential_ref
                assert first_ref
                assert stored_connection.status == "credentials_stored_unverified"
                assert stored_connection.sync_enabled is False
                # The database only contains an opaque reference, never token values.
                assert "alpha-private-access-token" not in str(stored_connection.configuration_json)

            assert await secret_store.get(first_ref) == first_values

            # Ordinary workspace members cannot write or rotate connector credentials.
            identity_state["identity"] = AuthenticatedIdentity(subject="member-a", issuer="test-issuer")
            denied = await client.put(url_a, json={"credentials": {"access_token": "no-access"}})
            assert denied.status_code == 403

            # A workspace-A request cannot address a workspace-B connection.
            identity_state["identity"] = AuthenticatedIdentity(subject="owner-a", issuer="test-issuer")
            cross_workspace_url = (
                f"/api/v1/workspaces/{workspace_a_id}/connections/"
                f"{connection_b_id}/credentials"
            )
            cross_workspace = await client.put(
                cross_workspace_url,
                json={"credentials": {"access_token": "cross-tenant-attempt"}},
            )
            assert cross_workspace.status_code == 404

            # Workspace B can store its own distinct credential set for the same provider account ID.
            identity_state["identity"] = AuthenticatedIdentity(subject="owner-b", issuer="test-issuer")
            url_b = (
                f"/api/v1/workspaces/{workspace_b_id}/connections/"
                f"{connection_b_id}/credentials"
            )
            beta_values = {"access_token": "beta-private-access-token"}
            stored_b = await client.put(url_b, json={"credentials": beta_values})
            assert stored_b.status_code == 200
            async with session_factory() as session:
                beta_connection = await session.get(IntegrationConnection, connection_b_id)
                beta_ref = beta_connection.credential_ref
            assert await secret_store.get(beta_ref) == beta_values
            assert await secret_store.get(first_ref) == first_values

            # The credential resolver requires both authenticated workspace membership
            # and a connection ID belonging to that same workspace.
            async with session_factory() as session:
                with pytest.raises(HTTPException) as cross_resolve:
                    await resolve_connection_credentials(
                        workspace_id=workspace_a_id,
                        connection_id=connection_b_id,
                        identity=AuthenticatedIdentity(subject="owner-a", issuer="test-issuer"),
                        session=session,
                        secret_store=secret_store,
                    )
                assert getattr(cross_resolve.value, "status_code", None) == 404

                resolved_a = await resolve_connection_credentials(
                    workspace_id=workspace_a_id,
                    connection_id=connection_a_id,
                    identity=AuthenticatedIdentity(subject="owner-a", issuer="test-issuer"),
                    session=session,
                    secret_store=secret_store,
                )
                assert resolved_a == first_values

            # Rotating credentials changes the reference and makes the previous one unavailable.
            identity_state["identity"] = AuthenticatedIdentity(subject="owner-a", issuer="test-issuer")
            replacement_values = {"access_token": "alpha-rotated-access-token"}
            rotated = await client.put(url_a, json={"credentials": replacement_values})
            assert rotated.status_code == 200
            async with session_factory() as session:
                refreshed = await session.get(IntegrationConnection, connection_a_id)
                second_ref = refreshed.credential_ref
            assert second_ref != first_ref
            assert await secret_store.get(second_ref) == replacement_values
            with pytest.raises(SecretNotFound):
                await secret_store.get(first_ref)

            revoked = await client.delete(url_a)
            assert revoked.status_code == 200
            assert revoked.json()["credential_configured"] is False
            assert revoked.json()["secret_deleted"] is True
            assert revoked.json()["cleanup_pending"] is False
            async with session_factory() as session:
                revoked_connection = await session.get(IntegrationConnection, connection_a_id)
                assert revoked_connection.credential_ref is None
                assert revoked_connection.sync_enabled is False
                audit = (await session.scalars(
                    select(IntegrationCredentialAudit).where(
                        IntegrationCredentialAudit.connection_id == connection_a_id
                    ).order_by(IntegrationCredentialAudit.created_at.asc())
                )).all()
                assert [item.action for item in audit] == ["stored", "rotated", "revoked"]
                assert all("private" not in item.action for item in audit)
            with pytest.raises(SecretNotFound):
                await secret_store.get(second_ref)

    finally:
        app.dependency_overrides.clear()
        await engine.dispose()