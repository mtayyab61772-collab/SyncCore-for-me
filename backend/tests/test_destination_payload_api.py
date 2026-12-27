

import pytest
import httpx
from uuid import UUID
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import destination_payloads as payload_api
from app.api import sync_safety as safety_api
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.core.errors import install_safe_validation_error_handler
from app.database import get_db_session
from app.models import (
    Base,
    DestinationMappingRule,
    DestinationMappingRuleAudit,
    IntegrationConnection,
    Workspace,
    WorkspaceMember,
    WorkspaceSyncEvent,
    WorkspaceSyncPayloadPreview,
    WorkspaceSyncOperation,
    WorkspaceSyncRun,
)
from app.services.secret_store import InMemorySecretStore


@pytest.mark.asyncio
async def test_destination_profile_approval_and_payload_preview_are_workspace_scoped(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    secrets = InMemorySecretStore()
    target_state = {"title": "Payload Example", "duplicate": False, "updated_at": "2026-12-20T10:00:00Z"}

    async with session_factory() as session:
        workspace = Workspace(name="Payload Workspace", slug="payload-workspace")
        session.add(workspace)
        await session.flush()
        source = IntegrationConnection(
            workspace_id=workspace.id,
            provider="shopify",
            external_account_id="source.myshopify.com",
            configuration_json={"shop_domain": "source.myshopify.com"},
            credential_ref="synccore://payload/source",
            status="connected",
            sync_enabled=False,
        )
        target = IntegrationConnection(
            workspace_id=workspace.id,
            provider="shopify",
            external_account_id="target.myshopify.com",
            configuration_json={"shop_domain": "target.myshopify.com"},
            credential_ref="synccore://payload/target",
            status="connected",
            sync_enabled=False,
        )
        session.add_all([
            source, target,
            WorkspaceMember(
                workspace_id=workspace.id, identity_provider="test-issuer",
                external_user_id="payload-admin", role="owner", status="active",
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
            correlation_id="payload-correlation",
            requested_by="payload-admin",
            summary_json={},
        )
        session.add(run)
        await secrets.put("synccore://payload/source", {
            "client_id": "source-client", "client_secret": "source-secret"
        })
        await secrets.put("synccore://payload/target", {
            "client_id": "target-client", "client_secret": "target-secret"
        })
        await session.commit()
        workspace_id, source_id, target_id, run_id = workspace.id, source.id, target.id, run.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="payload-admin", issuer="test-issuer")

    def fake_build(connection, credentials):
        return {
            "connection_id": str(connection.id),
            "provider": connection.provider,
            "credentials": credentials,
        }

    async def fake_fetch(provider, connector, entity_type, *, limit=50, cursor=None):
        suffix = "source" if connector["connection_id"] == str(source_id) else "target"
        item_id = "source-product-001" if suffix == "source" else "target-product-001"
        items = [{
            "external_id": item_id,
            "updated_at": target_state["updated_at"] if suffix == "target" else "2026-12-20T09:00:00Z",
            "title": "Payload Example" if suffix == "source" else target_state["title"],
            "vendor": "Example Vendor",
            "variants": [{
                "id": suffix + "-variant-001",
                "sku": "SKU-001",
                "price": "10.00",
            }],
        }]
        if suffix == "target" and target_state["duplicate"]:
            items.append({
                "external_id": "target-product-002",
                "title": "Second target product",
                "vendor": "Example Vendor",
                "variants": [{
                    "id": "target-variant-002",
                    "sku": "SKU-001",
                    "price": "10.00",
                }],
            })
        return {
            "provider": provider,
            "entity_type": entity_type,
            "mode": "read_only",
            "data": {"items": items, "has_next_page": False},
        }

    monkeypatch.setattr(payload_api, "get_secret_store", lambda: secrets)
    monkeypatch.setattr(payload_api, "build_workspace_connector", fake_build)
    monkeypatch.setattr(payload_api, "fetch_workspace_data", fake_fetch)
    monkeypatch.setattr(safety_api, "get_secret_store", lambda: secrets)
    monkeypatch.setattr(safety_api, "build_workspace_connector", fake_build)
    monkeypatch.setattr(safety_api, "fetch_workspace_data", fake_fetch)

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(payload_api.router)
    app.include_router(safety_api.router)
    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            title_rule = await client.post(
                f"/api/v1/workspaces/{workspace_id}/sync/profiles/shopify/rules",
                json={
                    "canonical_path": "product.name",
                    "target_path": "title",
                    "transforms": ["trim"],
                    "description": "Map canonical product name to destination title.",
                },
            )
            assert title_rule.status_code == 201, title_rule.text
            title_rule_id = title_rule.json()["rule"]["id"]
            assert title_rule.json()["rule"]["approval_status"] == "pending"

            sku_rule = await client.post(
                f"/api/v1/workspaces/{workspace_id}/sync/profiles/shopify/rules",
                json={
                    "canonical_path": "product.sku",
                    "target_path": "variants.0.sku",
                    "transforms": ["trim"],
                },
            )
            assert sku_rule.status_code == 201, sku_rule.text
            sku_rule_id = sku_rule.json()["rule"]["id"]

            unsupported = await client.post(
                f"/api/v1/workspaces/{workspace_id}/sync/profiles/shopify/rules",
                json={
                    "canonical_path": "product.name",
                    "target_path": "adminAccessToken",
                },
            )
            assert unsupported.status_code == 422

            for rule_id in (title_rule_id, sku_rule_id):
                approved = await client.post(
                    f"/api/v1/workspaces/{workspace_id}/sync/profiles/shopify/rules/{rule_id}/approval",
                    json={"approved": True, "note": "Reviewed against the destination preview contract."},
                )
                assert approved.status_code == 200, approved.text
                assert approved.json()["rule"]["approved"] is True

            rules = await client.get(
                f"/api/v1/workspaces/{workspace_id}/sync/profiles/shopify/rules"
            )
            assert rules.status_code == 200
            assert rules.json()["count"] == 2

            preview_response = await client.post(
                f"/api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/payload-previews",
                json={"limit": 10},
            )
            assert preview_response.status_code == 201, preview_response.text
            payload = preview_response.json()
            assert payload["preview"]["status"] == "ready_for_review", payload["result"]["review_items"]
            assert payload["preview"]["candidate_count"] == 1
            assert payload["preview"]["ready_count"] == 1
            assert payload["result"]["writes_performed"] == 0
            assert payload["result"]["execution_enabled"] is False
            candidate = payload["result"]["items"][0]
            assert candidate["identity_status"] == "matched_exact_sku"
            assert candidate["target_provider_version"] == target_state["updated_at"]
            assert candidate["action_candidate"] == "update_candidate"
            assert candidate["payload_preview"]["payload"]["title"] == "Payload Example"
            assert candidate["payload_preview"]["payload"]["variants"] == [{"sku": "SKU-001"}]
            preview_id = payload["preview"]["id"]

            detail = await client.get(
                f"/api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/payload-previews/{preview_id}"
            )
            assert detail.status_code == 200, detail.text
            assert detail.json()["result"]["items"][0]["target_record_id"] == "target-product-001"
            assert detail.json()["result"]["items"][0]["source_snapshot_hash"]
            assert detail.json()["result"]["items"][0]["target_snapshot_hash"]
            assert detail.json()["result"]["items"][0]["payload_hash"]
            assert detail.json()["result"]["items"][0]["profile_hash"]

            safety_url = f"/api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/safety-checks"
            first_check = await client.post(safety_url, json={"limit": 10})
            assert first_check.status_code == 201, first_check.text
            assert first_check.json()["summary"]["ready_for_review"] == 1
            assert first_check.json()["operations"][0]["status"] == "ready_for_review"
            assert first_check.json()["operations"][0]["execution_enabled"] is False

            replay_check = await client.post(safety_url, json={"limit": 10})
            assert replay_check.status_code == 201, replay_check.text
            assert replay_check.json()["summary"]["replay_detected"] == 1
            assert replay_check.json()["operations"][0]["status"] == "replay_detected"
            assert replay_check.json()["operations"][0]["seen_count"] == 2

            target_state["title"] = "Externally edited target"
            target_state["updated_at"] = "2026-12-20T10:05:00Z"
            changed_check = await client.post(safety_url, json={"limit": 10})
            assert changed_check.status_code == 201, changed_check.text
            assert changed_check.json()["summary"]["conflicts"] == 1
            assert "TARGET_CHANGED_SINCE_PREVIEW" in changed_check.json()["operations"][0]["conflict_codes"]
            assert "TARGET_PROVIDER_VERSION_CHANGED" in changed_check.json()["operations"][0]["conflict_codes"]

            conflicts = await client.get(
                f"/api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/conflicts"
            )
            assert conflicts.status_code == 200
            assert conflicts.json()["count"] == 1

            target_state["duplicate"] = True
            duplicate_check = await client.post(safety_url, json={"limit": 10})
            assert duplicate_check.status_code == 201, duplicate_check.text
            assert "DUPLICATE_TARGET_SKU" in duplicate_check.json()["operations"][0]["conflict_codes"]

        async with session_factory() as session:
            preview_row = await session.get(WorkspaceSyncPayloadPreview, UUID(preview_id))
            assert preview_row is not None
            assert preview_row.preview_hash
            events = (await session.scalars(
                select(WorkspaceSyncEvent).where(
                    WorkspaceSyncEvent.run_id == run_id,
                    WorkspaceSyncEvent.event_code == "DESTINATION_PAYLOAD_PREVIEW_CREATED",
                )
            )).all()
            assert len(events) == 1
            operations = (await session.scalars(
                select(WorkspaceSyncOperation).where(
                    WorkspaceSyncOperation.workspace_id == workspace_id
                )
            )).all()
            assert len(operations) == 2
            assert sorted(operation.status for operation in operations) == ["conflict", "replay_detected"]
            conflict_operation = next(operation for operation in operations if operation.status == "conflict")
            assert "DUPLICATE_TARGET_SKU" in conflict_operation.conflict_codes_json
            audits = (await session.scalars(
                select(DestinationMappingRuleAudit).where(
                    DestinationMappingRuleAudit.workspace_id == workspace_id
                )
            )).all()
            assert [audit.action for audit in audits] == ["approved", "approved"]
            assert all("source-secret" not in str(audit.note) for audit in audits)
            saved_source = await session.get(IntegrationConnection, source_id)
            saved_target = await session.get(IntegrationConnection, target_id)
            assert saved_source.sync_enabled is False
            assert saved_target.sync_enabled is False
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()
