import pytest
import httpx
from uuid import UUID
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import sync_orchestration as sync_api
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.core.errors import install_safe_validation_error_handler
from app.database import get_db_session
from app.models import (
    Base,
    IntegrationConnection,
    SemanticMappingRuleRecord,
    Workspace,
    WorkspaceMember,
    WorkspaceSyncEvent,
    WorkspaceSyncRun,
)
from app.semantic_mapping.rules import MappingRule
from app.services.secret_store import InMemorySecretStore
from app.services.sync_planner import build_product_sync_plan


def _mapping_rule(provider, path, concept, rule_id):
    return MappingRule(
        rule_id=rule_id,
        provider=provider,
        source_path=path,
        concept_id=concept,
        approved=True,
        transforms=("trim",),
    )


def test_product_sync_plan_only_matches_exact_approved_canonical_sku():
    source_rules = [
        _mapping_rule("shopify", "sku", "product.sku", "shopify-sku"),
        _mapping_rule("shopify", "title", "product.name", "shopify-name"),
    ]
    target_rules = [
        _mapping_rule("sap_s4hana", "SKU", "product.sku", "sap-sku"),
        _mapping_rule("sap_s4hana", "Name", "product.name", "sap-name"),
    ]
    plan = build_product_sync_plan(
        source_provider="shopify",
        target_provider="sap_s4hana",
        source_records=[
            {"external_id": "shopify-1", "title": "Same product name", "sku": "SKU-1"},
            {"external_id": "shopify-2", "title": "Name-only candidate"},
        ],
        target_records=[
            {"Product": "sap-1", "Name": "Same product name", "SKU": "SKU-1"},
            {"Product": "sap-2", "Name": "Name-only candidate", "SKU": "SKU-2"},
        ],
        source_rules=source_rules,
        target_rules=target_rules,
        source_sample_complete=True,
        target_sample_complete=True,
    )
    assert plan["summary"]["exact_sku_matches"] == 1
    assert plan["items"][0]["identity_status"] == "matched_exact_sku"
    assert plan["items"][0]["matched_by"] == "canonical.product.sku"
    assert plan["items"][1]["identity_status"] == "source_sku_missing"
    assert plan["items"][1]["target_record_id"] is None
    assert plan["writes_performed"] == 0
    assert plan["execution_enabled"] is False


def test_product_sync_plan_marks_duplicate_skus_and_truncated_target_sample():
    source_rules = [
        _mapping_rule("shopify", "sku", "product.sku", "shopify-sku"),
        _mapping_rule("shopify", "title", "product.name", "shopify-name"),
    ]
    target_rules = [
        _mapping_rule("sap_s4hana", "SKU", "product.sku", "sap-sku"),
        _mapping_rule("sap_s4hana", "Name", "product.name", "sap-name"),
    ]
    duplicate = build_product_sync_plan(
        source_provider="shopify",
        target_provider="sap_s4hana",
        source_records=[
            {"external_id": "s1", "title": "A", "sku": "DUP"},
            {"external_id": "s2", "title": "B", "sku": "DUP"},
        ],
        target_records=[{"Product": "t1", "Name": "A", "SKU": "DUP"}],
        source_rules=source_rules,
        target_rules=target_rules,
        source_sample_complete=True,
        target_sample_complete=True,
    )
    assert all(item["identity_status"] == "duplicate_source_sku" for item in duplicate["items"])
    assert duplicate["status"] == "needs_review"

    incomplete = build_product_sync_plan(
        source_provider="shopify",
        target_provider="sap_s4hana",
        source_records=[{"external_id": "s3", "title": "C", "sku": "OTHER"}],
        target_records=[{"Product": "t1", "Name": "A", "SKU": "OTHER"}],
        source_rules=source_rules,
        target_rules=target_rules,
        source_sample_complete=True,
        target_sample_complete=False,
    )
    assert incomplete["items"][0]["identity_status"] == "target_sample_incomplete_match_candidate"
    assert incomplete["items"][0]["target_record_id"] == "t1"
    assert incomplete["summary"]["exact_sku_matches"] == 0
    assert incomplete["status"] == "needs_review"


def test_product_sync_plan_never_matches_using_name_or_provider_ids():
    source_rules = [
        _mapping_rule("shopify", "title", "product.name", "shopify-name"),
        _mapping_rule("shopify", "external_id", "product.identifier.shopify_product_id", "shopify-id"),
    ]
    target_rules = [
        _mapping_rule("sap_s4hana", "Name", "product.name", "sap-name"),
        _mapping_rule("sap_s4hana", "Product", "product.identifier.sap_product_id", "sap-id"),
    ]
    plan = build_product_sync_plan(
        source_provider="shopify",
        target_provider="sap_s4hana",
        source_records=[{"external_id": "same-id", "title": "Same name"}],
        target_records=[{"Product": "same-id", "Name": "Same name"}],
        source_rules=source_rules,
        target_rules=target_rules,
        source_sample_complete=True,
        target_sample_complete=True,
    )
    assert plan["summary"]["exact_sku_matches"] == 0
    assert plan["items"][0]["identity_status"] == "source_sku_missing"


@pytest.mark.asyncio
async def test_workspace_sync_plan_uses_scoped_credentials_and_persists_workspace_audit(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    secret_store = InMemorySecretStore()
    async with session_factory() as session:
        workspace = Workspace(name="Plan Workspace", slug="plan-workspace")
        session.add(workspace)
        await session.flush()
        source = IntegrationConnection(
            workspace_id=workspace.id,
            provider="shopify",
            external_account_id="plan-shop.myshopify.com",
            configuration_json={"shop_domain": "plan-shop.myshopify.com"},
            credential_ref="synccore://plan/source",
            status="connected",
            sync_enabled=False,
        )
        target = IntegrationConnection(
            workspace_id=workspace.id,
            provider="sap_s4hana",
            external_account_id="sap-sandbox",
            credential_ref="synccore://plan/target",
            status="connected",
            sync_enabled=False,
        )
        session.add_all([
            source,
            target,
            WorkspaceMember(
                workspace_id=workspace.id,
                identity_provider="test-issuer",
                external_user_id="plan-owner",
                role="owner",
                status="active",
            ),
            SemanticMappingRuleRecord(
                workspace_id=workspace.id, provider="shopify", entity_type="product",
                source_path="sku", concept_id="product.sku", transforms_json=["trim"],
                approved=True, approval_status="approved", version=1,
                description="", created_by="plan-owner", approved_by="plan-owner",
            ),
            SemanticMappingRuleRecord(
                workspace_id=workspace.id, provider="shopify", entity_type="product",
                source_path="title", concept_id="product.name", transforms_json=["trim"],
                approved=True, approval_status="approved", version=1,
                description="", created_by="plan-owner", approved_by="plan-owner",
            ),
            SemanticMappingRuleRecord(
                workspace_id=workspace.id, provider="sap_s4hana", entity_type="product",
                source_path="SKU", concept_id="product.sku", transforms_json=["trim"],
                approved=True, approval_status="approved", version=1,
                description="", created_by="plan-owner", approved_by="plan-owner",
            ),
            SemanticMappingRuleRecord(
                workspace_id=workspace.id, provider="sap_s4hana", entity_type="product",
                source_path="Name", concept_id="product.name", transforms_json=["trim"],
                approved=True, approval_status="approved", version=1,
                description="", created_by="plan-owner", approved_by="plan-owner",
            ),
        ])
        await secret_store.put("synccore://plan/source", {"client_id": "source-client", "client_secret": "source-secret"})
        await secret_store.put("synccore://plan/target", {"api_key": "target-api-key"})
        await session.commit()
        workspace_id = workspace.id
        source_id = source.id
        target_id = target.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="plan-owner", issuer="test-issuer")

    def fake_build(connection, credentials):
        return {"connection_id": str(connection.id), "provider": connection.provider, "credentials": credentials}

    async def fake_fetch(provider, connector, entity_type, *, limit=50, cursor=None):
        if connector["connection_id"] == str(source_id):
            records = [{"external_id": "shopify-001", "title": "Example product", "sku": "SKU-001"}]
            return {
                "provider": provider, "entity_type": entity_type, "mode": "read_only",
                "data": {"items": records, "has_next_page": False},
            }
        records = [{"Product": "sap-001", "Name": "Example product", "SKU": "SKU-001"}]
        return {
            "provider": provider, "entity_type": entity_type, "mode": "read_only",
            "data": {"items": records, "pagination": {"next_page_available": False}},
        }

    monkeypatch.setattr(sync_api, "get_secret_store", lambda: secret_store)
    monkeypatch.setattr(sync_api, "build_workspace_connector", fake_build)
    monkeypatch.setattr(sync_api, "fetch_workspace_data", fake_fetch)

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(sync_api.router)
    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            url = f"/api/v1/workspaces/{workspace_id}/sync/plans"
            response = await client.post(url, json={
                "source_connection_id": str(source_id),
                "target_connection_id": str(target_id),
                "entity_type": "product",
                "limit": 25,
            })
            assert response.status_code == 201, response.text
            payload = response.json()
            assert payload["run"]["status"] == "plan_ready"
            assert payload["run"]["mode"] == "preview_only"
            assert payload["run"]["exact_sku_matches"] == 1
            assert payload["run"]["writes_performed"] == 0
            assert payload["run"]["execution_enabled"] is False
            assert payload["plan"]["items"][0]["identity_status"] == "matched_exact_sku"
            assert payload["plan"]["writes_performed"] == 0
            run_id = UUID(payload["run"]["id"])

            detail = await client.get(f"/api/v1/workspaces/{workspace_id}/sync/runs/{run_id}")
            assert detail.status_code == 200, detail.text
            assert any(item["event_code"] == "SYNC_PLAN_CREATED" for item in detail.json()["events"])

            listing = await client.get(f"/api/v1/workspaces/{workspace_id}/sync/runs")
            assert listing.status_code == 200
            assert listing.json()["count"] == 1

        async with session_factory() as session:
            saved_source = await session.get(IntegrationConnection, source_id)
            saved_target = await session.get(IntegrationConnection, target_id)
            assert saved_source.sync_enabled is False
            assert saved_target.sync_enabled is False
            run = await session.get(WorkspaceSyncRun, run_id)
            assert run.status == "plan_ready"
            events = (await session.scalars(
                select(WorkspaceSyncEvent).where(WorkspaceSyncEvent.run_id == run.id)
            )).all()
            assert len(events) == 2
            assert all(event.workspace_id == workspace_id for event in events)
            assert all("source-secret" not in str(event.details_json) for event in events)
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_workspace_sync_history_is_not_visible_across_workspaces():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        workspace_a = Workspace(name="Workspace A", slug="workspace-a")
        workspace_b = Workspace(name="Workspace B", slug="workspace-b")
        session.add_all([workspace_a, workspace_b])
        await session.flush()
        source = IntegrationConnection(
            workspace_id=workspace_a.id, provider="shopify",
            external_account_id="a.myshopify.com",
        )
        target = IntegrationConnection(
            workspace_id=workspace_a.id, provider="sap_s4hana",
            external_account_id="sap-a",
        )
        session.add_all([source, target])
        await session.flush()
        run = WorkspaceSyncRun(
            workspace_id=workspace_a.id,
            source_connection_id=source.id,
            target_connection_id=target.id,
            source_provider="shopify",
            target_provider="sap_s4hana",
            entity_type="product",
            mode="preview_only",
            status="needs_review",
            policy_version="product-sync-plan-v1",
            correlation_id="correlation-a",
            requested_by="user-a",
            summary_json={},
        )
        session.add_all([
            run,
            WorkspaceMember(
                workspace_id=workspace_b.id,
                identity_provider="test-issuer",
                external_user_id="user-b",
                role="owner",
                status="active",
            ),
        ])
        await session.commit()
        workspace_b_id = workspace_b.id
        run_id = run.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="user-b", issuer="test-issuer")

    app = FastAPI()
    app.include_router(sync_api.router)
    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.get(
                f"/api/v1/workspaces/{workspace_b_id}/sync/runs/{run_id}"
            )
            assert response.status_code == 404
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()