from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import sync_authorizations as authorization_api
from app.api import sync_execution as execution_api
from app.config import Settings
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.database import get_db_session
from app.models import (
    Base,
    IntegrationConnection,
    Workspace,
    WorkspaceMember,
    WorkspaceSyncEvent,
    WorkspaceSyncExecutionAuthorization,
    WorkspaceSyncExecutionAuthorizationAudit,
    WorkspaceSyncOperation,
    WorkspaceSyncPayloadPreview,
    WorkspaceSyncRun,
)


async def _setup_app(*, operation_status="ready_for_review", last_seen_minutes_ago=0):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    identity_state = {"subject": "requester"}

    async with session_factory() as session:
        workspace = Workspace(name="Approval Workspace", slug=f"approval-{uuid4().hex[:12]}")
        session.add(workspace)
        await session.flush()
        source = IntegrationConnection(
            workspace_id=workspace.id,
            provider="shopify",
            external_account_id="approval-source.myshopify.com",
            status="connected",
            sync_enabled=False,
        )
        target = IntegrationConnection(
            workspace_id=workspace.id,
            provider="shopify",
            external_account_id="approval-target.myshopify.com",
            status="connected",
            sync_enabled=False,
        )
        session.add_all([
            source,
            target,
            WorkspaceMember(
                workspace_id=workspace.id,
                identity_provider="test-issuer",
                external_user_id="requester",
                role="owner",
                status="active",
            ),
            WorkspaceMember(
                workspace_id=workspace.id,
                identity_provider="test-issuer",
                external_user_id="approver",
                role="admin",
                status="active",
            ),
            WorkspaceMember(
                workspace_id=workspace.id,
                identity_provider="test-issuer",
                external_user_id="ordinary-member",
                role="member",
                status="active",
            ),
        ])
        await session.flush()
        run = WorkspaceSyncRun(
            workspace_id=workspace.id,
            source_connection_id=source.id,
            target_connection_id=target.id,
            source_provider="shopify",
            target_provider="shopify",
            entity_type="product",
            mode="preview_only",
            status="plan_ready",
            policy_version="product-sync-plan-v1",
            correlation_id=uuid4().hex,
            requested_by="requester",
            summary_json={},
        )
        session.add(run)
        await session.flush()

        preview_id = uuid4()
        fingerprints = {
            "source_snapshot_hash": "a" * 64,
            "target_snapshot_hash": "b" * 64,
            "payload_hash": "c" * 64,
            "profile_hash": "d" * 64,
            "target_provider_version": "2026-12-20T10:00:00Z",
        }
        preview = WorkspaceSyncPayloadPreview(
            id=preview_id,
            workspace_id=workspace.id,
            run_id=run.id,
            target_provider="shopify",
            contract_id="synccore.shopify.product-preview.v1",
            preview_hash="e" * 64,
            status="ready_for_review",
            candidate_count=1,
            ready_count=1,
            preview_json={
                "items": [{
                    "source_record_id": "source-product-1",
                    "target_record_id": "gid://shopify/Product/12345",
                    "identity_status": "matched_exact_sku",
                    "payload_preview": {
                        "status": "ready_for_review",
                        "payload_format": "synccore_staging_contract_not_provider_api_request",
                        "payload": {"title": "Approved title"},
                    },
                    **fingerprints,
                }],
            },
            created_by="requester",
        )
        session.add(preview)
        await session.flush()
        operation = WorkspaceSyncOperation(
            workspace_id=workspace.id,
            run_id=run.id,
            last_seen_run_id=run.id,
            preview_id=preview.id,
            source_connection_id=source.id,
            target_connection_id=target.id,
            source_provider="shopify",
            target_provider="shopify",
            entity_type="product",
            source_record_id="source-product-1",
            target_record_id="gid://shopify/Product/12345",
            logical_operation_key="f" * 64,
            idempotency_key="1" * 64,
            payload_hash=fingerprints["payload_hash"],
            source_snapshot_hash=fingerprints["source_snapshot_hash"],
            target_snapshot_hash=fingerprints["target_snapshot_hash"],
            target_provider_version=fingerprints["target_provider_version"],
            mapping_profile_hash=fingerprints["profile_hash"],
            status=operation_status,
            conflict_codes_json=[] if operation_status == "ready_for_review" else ["DUPLICATE_TARGET_SKU"],
            seen_count=1,
            metadata_json={"execution_enabled": False},
            last_seen_at=datetime.now(timezone.utc) - timedelta(minutes=last_seen_minutes_ago),
        )
        session.add(operation)
        await session.commit()
        workspace_id, run_id, operation_id = workspace.id, run.id, operation.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject=identity_state["subject"], issuer="test-issuer")

    app = FastAPI()
    app.include_router(authorization_api.router)
    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    )
    return engine, session_factory, identity_state, client, workspace_id, run_id, operation_id


@pytest.mark.asyncio
async def test_two_person_approval_is_hash_bound_audited_and_revocable():
    (
        engine, session_factory, identity_state, client,
        workspace_id, run_id, operation_id,
    ) = await _setup_app()
    base = f"/api/v1/workspaces/{workspace_id}/sync/runs/{run_id}"
    try:
        requested = await client.post(
            f"{base}/operations/{operation_id}/authorization-requests",
            json={"reason": "Reviewed the exact source and target product values."},
        )
        assert requested.status_code == 201, requested.text
        authorization = requested.json()["authorization"]
        assert authorization["status"] == "pending"
        assert authorization["target_provider_version"] == "2026-12-20T10:00:00Z"
        assert authorization["provider_writes_authorized"] is False
        authorization_id = authorization["id"]

        duplicate_request = await client.post(
            f"{base}/operations/{operation_id}/authorization-requests",
            json={"reason": "Second request for the same operation."},
        )
        assert duplicate_request.status_code == 409

        self_approval = await client.post(
            f"{base}/authorizations/{authorization_id}/decision",
            json={"approved": True, "note": "I approve my own request."},
        )
        assert self_approval.status_code == 403
        assert "different approver" in self_approval.json()["detail"]

        identity_state["subject"] = "ordinary-member"
        non_admin = await client.post(
            f"{base}/authorizations/{authorization_id}/decision",
            json={"approved": True, "note": "I am not an administrator."},
        )
        assert non_admin.status_code == 403

        identity_state["subject"] = "approver"
        approved = await client.post(
            f"{base}/authorizations/{authorization_id}/decision",
            json={"approved": True, "note": "Reviewed fingerprints and approved the future gate."},
        )
        assert approved.status_code == 200, approved.text
        approved_body = approved.json()["authorization"]
        assert approved_body["status"] == "approved"
        assert approved_body["approval_gate_passed"] is True
        assert approved_body["provider_writes_authorized"] is False
        assert approved_body["execution_enabled"] is False
        assert approved_body["writes_performed"] == 0

        history = await client.get(f"{base}/authorizations/{authorization_id}")
        assert history.status_code == 200
        assert [item["action"] for item in history.json()["audit"]] == ["requested", "approved"]

        revoked = await client.post(
            f"{base}/authorizations/{authorization_id}/revocation",
            json={"note": "Revoked after the reviewer requested a new validation cycle."},
        )
        assert revoked.status_code == 200
        assert revoked.json()["authorization"]["status"] == "revoked"
        assert revoked.json()["authorization"]["approval_gate_passed"] is False

        async with session_factory() as session:
            audit = (await session.scalars(select(
                WorkspaceSyncExecutionAuthorizationAudit
            ).where(
                WorkspaceSyncExecutionAuthorizationAudit.workspace_id == workspace_id
            ).order_by(WorkspaceSyncExecutionAuthorizationAudit.created_at.asc()))).all()
            assert [row.action for row in audit] == ["requested", "approved", "revoked"]
            events = (await session.scalars(select(WorkspaceSyncEvent).where(
                WorkspaceSyncEvent.run_id == run_id
            ))).all()
            assert {row.event_code for row in events} >= {
                "SYNC_EXECUTION_APPROVAL_REQUESTED",
                "SYNC_EXECUTION_APPROVAL_GRANTED",
                "SYNC_EXECUTION_APPROVAL_REVOKED",
            }
            connections = (await session.scalars(select(IntegrationConnection).where(
                IntegrationConnection.workspace_id == workspace_id
            ))).all()
            assert all(connection.sync_enabled is False for connection in connections)
    finally:
        await client.aclose()
        await engine.dispose()


@pytest.mark.asyncio
async def test_conflicted_operation_cannot_request_approval():
    engine, _, _, client, workspace_id, run_id, operation_id = await _setup_app(
        operation_status="conflict"
    )
    try:
        response = await client.post(
            f"/api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/operations/{operation_id}/authorization-requests",
            json={"reason": "Request approval despite the detected conflict."},
        )
        assert response.status_code == 409
        assert "conflict-free" in response.json()["detail"]
    finally:
        await client.aclose()
        await engine.dispose()


@pytest.mark.asyncio
async def test_stale_safety_check_cannot_enter_approval_gate():
    engine, _, _, client, workspace_id, run_id, operation_id = await _setup_app(
        last_seen_minutes_ago=20
    )
    try:
        response = await client.post(
            f"/api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/operations/{operation_id}/authorization-requests",
            json={"reason": "Request approval for an old safety check."},
        )
        assert response.status_code == 409
        assert "safety check is stale" in response.json()["detail"]
    finally:
        await client.aclose()
        await engine.dispose()


@pytest.mark.asyncio
async def test_fingerprint_change_after_request_marks_authorization_stale():
    (
        engine, session_factory, identity_state, client,
        workspace_id, run_id, operation_id,
    ) = await _setup_app()
    base = f"/api/v1/workspaces/{workspace_id}/sync/runs/{run_id}"
    try:
        requested = await client.post(
            f"{base}/operations/{operation_id}/authorization-requests",
            json={"reason": "Review this immutable operation snapshot."},
        )
        assert requested.status_code == 201, requested.text
        authorization_id = requested.json()["authorization"]["id"]

        async with session_factory() as session:
            operation = await session.get(WorkspaceSyncOperation, operation_id)
            operation.payload_hash = "9" * 64
            await session.commit()

        identity_state["subject"] = "approver"
        decision = await client.post(
            f"{base}/authorizations/{authorization_id}/decision",
            json={"approved": True, "note": "Approve despite the changed snapshot."},
        )
        assert decision.status_code == 409
        assert "stale" in decision.text.lower()

        async with session_factory() as session:
            authorization = await session.get(
                WorkspaceSyncExecutionAuthorization, UUID(authorization_id)
            )
            assert authorization.status == "stale"
            assert authorization.decided_by is None
    finally:
        await client.aclose()
        await engine.dispose()


@pytest.mark.asyncio
async def test_controlled_execution_dry_run_is_idempotent_and_live_mode_fails_closed(monkeypatch):
    (
        engine, _, identity_state, client,
        workspace_id, run_id, operation_id,
    ) = await _setup_app()
    client._transport.app.include_router(execution_api.router)
    monkeypatch.setattr(execution_api, "get_settings", lambda: Settings(shopify_write_enabled=False))
    base = f"/api/v1/workspaces/{workspace_id}/sync/runs/{run_id}"
    try:
        requested = await client.post(
            f"{base}/operations/{operation_id}/authorization-requests",
            json={"reason": "Reviewed the approved operation before dry run."},
        )
        assert requested.status_code == 201, requested.text
        authorization_id = requested.json()["authorization"]["id"]
        identity_state["subject"] = "approver"
        approved = await client.post(
            f"{base}/authorizations/{authorization_id}/decision",
            json={"approved": True, "note": "Approved after reviewing operation fingerprints."},
        )
        assert approved.status_code == 200, approved.text
        identity_state["subject"] = "requester"

        dry_run = await client.post(
            f"{base}/operations/{operation_id}/execution-attempts",
            json={"mode": "dry_run"},
        )
        assert dry_run.status_code == 201, dry_run.text
        attempt = dry_run.json()["attempt"]
        assert attempt["status"] == "dry_run_completed"
        assert attempt["result"]["provider_call_performed"] is False
        assert attempt["result"]["writes_performed"] == 0

        replay = await client.post(
            f"{base}/operations/{operation_id}/execution-attempts",
            json={"mode": "dry_run"},
        )
        assert replay.status_code == 201
        assert replay.json()["replayed"] is True
        assert replay.json()["attempt"]["id"] == attempt["id"]

        live = await client.post(
            f"{base}/operations/{operation_id}/execution-attempts",
            json={"mode": "execute"},
        )
        assert live.status_code == 201, live.text
        blocked = live.json()["attempt"]
        assert blocked["status"] == "blocked"
        assert blocked["reason_code"] == "SHOPIFY_WRITE_DISABLED"
        assert blocked["result"]["writes_performed"] == 0

        history = await client.get(f"{base}/execution-attempts")
        assert history.status_code == 200
        assert history.json()["count"] == 2
        assert history.json()["provider_writes_enabled"] is False
    finally:
        await client.aclose()
        await engine.dispose()


@pytest.mark.asyncio
async def test_approved_snapshot_reaches_shopify_adapter_and_replay_does_not_write_twice(monkeypatch):
    engine, _, identity_state, client, workspace_id, run_id, operation_id = await _setup_app()
    client._transport.app.include_router(execution_api.router)

    class FakeShopify:
        def __init__(self):
            self.settings = SimpleNamespace(shopify_shop_domain="approval-target.myshopify.com")
            self.version = "2026-12-20T10:00:00Z"
            self.product = {"title": "Old title", "vendor": "Example"}
            self.writes = 0
            self.reads = 0

        async def get_shop_and_scopes(self):
            return {"shop": {"domain": "approval-target.myshopify.com"},
                    "granted_scopes": ["read_products", "write_products"]}

        async def get_product_for_update(self, product_id):
            self.reads += 1
            return {"id": product_id, "updatedAt": self.version, **self.product}

        async def update_product_fields(self, product_id, fields):
            self.writes += 1
            self.product.update(fields)
            self.version = "2026-12-20T10:01:00Z"
            return {"id": product_id, "updated_at": self.version}

    fake = FakeShopify()
    async def fake_resolve(**kwargs):
        return {"client_id": "test-client", "client_secret": "test-secret"}

    monkeypatch.setattr(execution_api, "get_settings", lambda: Settings(shopify_write_enabled=True))
    monkeypatch.setattr(execution_api, "get_secret_store", lambda: object())
    monkeypatch.setattr(execution_api, "resolve_connection_credentials", fake_resolve)
    monkeypatch.setattr(execution_api, "build_workspace_connector", lambda *args, **kwargs: fake)

    base = f"/api/v1/workspaces/{workspace_id}/sync/runs/{run_id}"
    try:
        requested = await client.post(
            f"{base}/operations/{operation_id}/authorization-requests",
            json={"reason": "Approve the exact Shopify version and approved payload."},
        )
        assert requested.status_code == 201, requested.text
        authorization_id = requested.json()["authorization"]["id"]
        identity_state["subject"] = "approver"
        approved = await client.post(
            f"{base}/authorizations/{authorization_id}/decision",
            json={"approved": True, "note": "Approved after checking the target version."},
        )
        assert approved.status_code == 200, approved.text

        identity_state["subject"] = "requester"
        live = await client.post(
            f"{base}/operations/{operation_id}/execution-attempts",
            json={"mode": "execute"},
        )
        assert live.status_code == 201, live.text
        attempt = live.json()["attempt"]
        assert attempt["status"] == "succeeded"
        assert attempt["result"]["reconciliation_status"] == "verified"
        assert attempt["result"]["provider_write_performed"] is True
        assert fake.writes == 1
        assert fake.reads == 2

        replay = await client.post(
            f"{base}/operations/{operation_id}/execution-attempts",
            json={"mode": "execute"},
        )
        assert replay.status_code == 201, replay.text
        assert replay.json()["replayed"] is True
        assert fake.writes == 1
    finally:
        await client.aclose()
        await engine.dispose()


@pytest.mark.asyncio
async def test_shopify_version_change_after_authorization_request_blocks_approval():
    engine, session_factory, identity_state, client, workspace_id, run_id, operation_id = await _setup_app()
    base = f"/api/v1/workspaces/{workspace_id}/sync/runs/{run_id}"
    try:
        requested = await client.post(
            f"{base}/operations/{operation_id}/authorization-requests",
            json={"reason": "Request approval for this exact Shopify version."},
        )
        assert requested.status_code == 201, requested.text
        authorization_id = requested.json()["authorization"]["id"]
        async with session_factory() as session:
            operation = await session.get(WorkspaceSyncOperation, operation_id)
            operation.target_provider_version = "2026-12-20T10:02:00Z"
            await session.commit()

        identity_state["subject"] = "approver"
        decision = await client.post(
            f"{base}/authorizations/{authorization_id}/decision",
            json={"approved": True, "note": "Approve only if the version is unchanged."},
        )
        assert decision.status_code == 409
        async with session_factory() as session:
            authorization = await session.get(
                WorkspaceSyncExecutionAuthorization, UUID(authorization_id)
            )
            assert authorization.status == "stale"
    finally:
        await client.aclose()
        await engine.dispose()