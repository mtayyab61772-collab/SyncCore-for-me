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
            workspace_id=workspace_a.id, provider="generic_rest",
            external_account_id="a.example.com",
        )
        target = IntegrationConnection(
            workspace_id=workspace_a.id, provider="example_ecommerce",
            external_account_id="target-example_ecommerce",
        )
        session.add_all([source, target])
        await session.flush()
        run = WorkspaceSyncRun(
            workspace_id=workspace_a.id,
            source_connection_id=source.id,
            target_connection_id=target.id,
            source_provider="generic_rest",
            target_provider="example_ecommerce",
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



@pytest.mark.asyncio
async def test_workspace_sync_plan_supports_example_crm_source_to_example_erp_contact_as_review_only(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    secret_store = InMemorySecretStore()

    async with session_factory() as session:
        workspace = Workspace(name="Universal Plan Workspace", slug="universal-plan-workspace")
        session.add(workspace)
        await session.flush()
        source = IntegrationConnection(
            workspace_id=workspace.id,
            provider="example_crm_source",
            external_account_id="123456789",
            credential_ref="synccore://universal/source",
            status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
            sync_enabled=False,
        )
        target = IntegrationConnection(
            workspace_id=workspace.id,
            provider="example_erp",
            external_account_id="erp.example.com",
            configuration_json={"base_url": "https://erp.example.com"},
            credential_ref="synccore://universal/target",
            status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
            sync_enabled=False,
        )
        session.add_all([
            source,
            target,
            WorkspaceMember(
                workspace_id=workspace.id,
                identity_provider="test-issuer",
                external_user_id="universal-owner",
                role="owner",
                status="active",
            ),
            SemanticMappingRuleRecord(
                workspace_id=workspace.id, provider="example_crm_source", entity_type="contact",
                source_path="properties.email", concept_id="contact.email",
                transforms_json=["trim", "lowercase"], approved=True,
                approval_status="approved", version=1, description="",
                created_by="universal-owner", approved_by="universal-owner",
            ),
            SemanticMappingRuleRecord(
                workspace_id=workspace.id, provider="example_crm_source", entity_type="contact",
                source_path="properties.firstname", concept_id="contact.first_name",
                transforms_json=["trim"], approved=True,
                approval_status="approved", version=1, description="",
                created_by="universal-owner", approved_by="universal-owner",
            ),
            SemanticMappingRuleRecord(
                workspace_id=workspace.id, provider="example_crm_source", entity_type="contact",
                source_path="properties.lastname", concept_id="contact.last_name",
                transforms_json=["trim"], approved=True,
                approval_status="approved", version=1, description="",
                created_by="universal-owner", approved_by="universal-owner",
            ),
            SemanticMappingRuleRecord(
                workspace_id=workspace.id, provider="example_erp", entity_type="contact",
                source_path="email_id", concept_id="contact.email",
                transforms_json=["trim", "lowercase"], approved=True,
                approval_status="approved", version=1, description="",
                created_by="universal-owner", approved_by="universal-owner",
            ),
            SemanticMappingRuleRecord(
                workspace_id=workspace.id, provider="example_erp", entity_type="contact",
                source_path="first_name", concept_id="contact.first_name",
                transforms_json=["trim"], approved=True,
                approval_status="approved", version=1, description="",
                created_by="universal-owner", approved_by="universal-owner",
            ),
            SemanticMappingRuleRecord(
                workspace_id=workspace.id, provider="example_erp", entity_type="contact",
                source_path="last_name", concept_id="contact.last_name",
                transforms_json=["trim"], approved=True,
                approval_status="approved", version=1, description="",
                created_by="universal-owner", approved_by="universal-owner",
            ),
        ])
        await secret_store.put("synccore://universal/source", {"private_app_token": "example_crm_source-token"})
        await secret_store.put("synccore://universal/target", {"api_key": "erp-key", "api_secret": "erp-secret"})
        await session.commit()
        workspace_id = workspace.id
        source_id = source.id
        target_id = target.id

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="universal-owner", issuer="test-issuer")

    def fake_build(connection, credentials):
        return {"connection_id": str(connection.id), "provider": connection.provider}

    async def fake_fetch(provider, connector, entity_type, *, limit=50, cursor=None):
        if connector["connection_id"] == str(source_id):
            assert entity_type == "contact"
            records = [{
                "id": "hs-contact-1",
                "properties": {
                    "email": "ADA@example.com",
                    "firstname": "Ada",
                    "lastname": "Lovelace",
                },
            }]
        else:
            assert entity_type == "contact"
            records = [{
                "external_id": "CRM-CONTACT-1",
                "email_id": "ada@example.com",
                "first_name": "Ada",
                "last_name": "Lovelace",
            }]
        return {
            "provider": provider,
            "entity_type": entity_type,
            "mode": "read_only",
            "data": {"items": records, "has_more": False},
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
                "entity_type": "contact",
                "limit": 25,
            })
            assert response.status_code == 201, response.text
            payload = response.json()
            assert payload["run"]["entity_type"] == "contact"
            assert payload["run"]["status"] == "needs_review"
            assert payload["run"]["exact_sku_matches"] == 0
            assert payload["run"]["summary"]["identity_candidates_matched"] == 1
            item = payload["plan"]["items"][0]
            assert item["identity_status"] == "identity_candidate_requires_review"
            assert item["matched_by"] == ["attributes.email"]
            assert item["source_record_id"] == "hs-contact-1"
            assert item["target_record_id"] == "CRM-CONTACT-1"
            assert item["requires_human_review"] is True
            assert payload["plan"]["writes_performed"] == 0
            assert payload["plan"]["execution_enabled"] is False

            unsupported = await client.post(url, json={
                "source_connection_id": str(source_id),
                "target_connection_id": str(target_id),
                "entity_type": "employee",
                "limit": 25,
            })
            assert unsupported.status_code == 409

            run_id = UUID(payload["run"]["id"])
            detail = await client.get(
                f"/api/v1/workspaces/{workspace_id}/sync/runs/{run_id}"
            )
            assert detail.status_code == 200
            assert any(
                event["event_code"] == "IDENTITY_CANDIDATE_REQUIRES_REVIEW"
                for event in detail.json()["events"]
            )

        async with session_factory() as session:
            saved_source = await session.get(IntegrationConnection, source_id)
            saved_target = await session.get(IntegrationConnection, target_id)
            assert saved_source.sync_enabled is False
            assert saved_target.sync_enabled is False
            run = await session.get(WorkspaceSyncRun, run_id)
            assert run.status == "needs_review"
            assert run.policy_version == "universal-exact-candidate-review-v1"
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()