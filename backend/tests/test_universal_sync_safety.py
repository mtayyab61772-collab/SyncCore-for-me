import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import universal_sync_safety as safety_api
from app.api import sync_execution as execution_api
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.core.errors import install_safe_validation_error_handler
from app.database import get_db_session
from app.models import (
    Base,
    DestinationMappingRule,
    IntegrationConnection,
    SemanticMappingRuleRecord,
    Workspace,
    WorkspaceMember,
    WorkspaceSyncEvent,
    WorkspaceSyncOperation,
    WorkspaceSyncPayloadPreview,
    WorkspaceSyncRun,
    WorkspaceSyncExecutionAttempt,
)
from app.services.secret_store import InMemorySecretStore


TARGET_SCHEMA = {
    "contract_id": "example_erp.Contact.v1",
    "version": "1.0.0",
    "entity_type": "contact",
    "fields": {
        "email_id": {"type": "email", "required": True},
        "first_name": {"type": "string", "required": True},
        "last_name": {"type": "string"},
    },
    "required_fields": ["email_id", "first_name"],
}


@pytest.mark.asyncio
async def test_universal_safety_check_persists_snapshot_bound_review_only_operations(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        workspace = Workspace(name="Universal Safety", slug="universal-safety")
        session.add(workspace)
        await session.flush()
        source = IntegrationConnection(
            workspace_id=workspace.id,
            provider="example_crm_source",
            external_account_id="12345678",
            credential_ref="synccore://safety/source",
            configuration_json={},
            status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
            sync_enabled=False,
        )
        target = IntegrationConnection(
            workspace_id=workspace.id,
            provider="example_erp",
            external_account_id="erp.example.com",
            credential_ref="synccore://safety/target",
            configuration_json={"base_url": "https://erp.example.com"},
            status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
            sync_enabled=False,
        )
        member = WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="test-issuer",
            external_user_id="safety-owner",
            role="owner",
            status="active",
        )
        run = WorkspaceSyncRun(
            workspace_id=workspace.id,
            source_connection_id=source.id,
            target_connection_id=target.id,
            source_provider="example_crm_source",
            target_provider="example_erp",
            entity_type="contact",
            mode="preview_only",
            status="needs_review",
            policy_version="universal-exact-candidate-review-v1",
            correlation_id="universal-safety-" + workspace.slug,
            requested_by="safety-owner",
        )
        session.add_all([source, target, member])
        await session.flush()
        run.source_connection_id = source.id
        run.target_connection_id = target.id
        session.add(run)
        await session.flush()

        semantic_rules = [
            ("example_crm_source", "properties.email", "contact.email"),
            ("example_crm_source", "properties.firstname", "contact.first_name"),
            ("example_crm_source", "properties.lastname", "contact.last_name"),
            ("example_erp", "email_id", "contact.email"),
            ("example_erp", "first_name", "contact.first_name"),
            ("example_erp", "last_name", "contact.last_name"),
        ]
        for provider, source_path, concept_id in semantic_rules:
            session.add(SemanticMappingRuleRecord(
                workspace_id=workspace.id,
                provider=provider,
                entity_type="contact",
                source_path=source_path,
                concept_id=concept_id,
                transforms_json=["trim"],
                value_map_json=None,
                approved=True,
                approval_status="approved",
                version=1,
                description="approved contact identity mapping",
                created_by="safety-owner",
                approved_by="safety-owner",
            ))
        destination_rules = [
            ("attributes.email", "email_id"),
            ("attributes.first_name", "first_name"),
            ("attributes.last_name", "last_name"),
        ]
        for canonical_path, target_path in destination_rules:
            session.add(DestinationMappingRule(
                workspace_id=workspace.id,
                provider="example_erp",
                entity_type="contact",
                canonical_path=canonical_path,
                target_path=target_path,
                transforms_json=[],
                value_map_json=None,
                approved=True,
                approval_status="approved",
                version=1,
                description="approved staging mapping",
                created_by="safety-owner",
                approved_by="safety-owner",
            ))
        await session.commit()
        workspace_id = workspace.id
        source_id = source.id
        target_id = target.id
        run_id = run.id

    async def override_db():
        async with factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="safety-owner", issuer="test-issuer")

    async def fake_credentials(**kwargs):
        return {"workspace_connection": str(kwargs["connection_id"])}

    def fake_build(connection, credentials, settings=None):
        return {
            "connection_id": str(connection.id),
            "provider": connection.provider,
        }

    async def fake_fetch(provider, connector, entity_type, *, limit=50, cursor=None):
        assert entity_type == "contact"
        assert limit == 25
        if connector["connection_id"] == str(source_id):
            records = [{
                "id": "hs-contact-1",
                "properties": {
                    "email": "ADA@example.com",
                    "firstname": "Ada",
                    "lastname": "Lovelace",
                },
            }]
        else:
            records = [{
                "external_id": "CRM-CONTACT-1",
                "email_id": "ada@example.com",
                "first_name": "Ada",
                "last_name": "Lovelace",
                "modified": "2026-12-24T08:00:00",
            }]
        return {
            "provider": provider,
            "entity_type": entity_type,
            "mode": "read_only",
            "data": {"items": records, "has_more": False},
        }

    monkeypatch.setattr(safety_api, "resolve_connection_credentials", fake_credentials)
    monkeypatch.setattr(safety_api, "get_secret_store", lambda: InMemorySecretStore())
    monkeypatch.setattr(safety_api, "build_workspace_connector", fake_build)
    monkeypatch.setattr(safety_api, "fetch_workspace_data", fake_fetch)

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(safety_api.router)
    app.include_router(execution_api.router)
    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            url = (
                f"/api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/"
                "universal-safety-checks"
            )
            response = await client.post(url, json={
                "limit": 25,
                "target_schema": TARGET_SCHEMA,
            })
            assert response.status_code == 201, response.text
            payload = response.json()
            summary = payload["summary"]
            assert summary["entity_type"] == "contact"
            assert summary["checked_candidates"] == 1
            assert summary["review_only"] == 1
            assert summary["conflicts"] == 1
            assert summary["execution_enabled"] is False
            assert summary["writes_performed"] == 0

            item = payload["preview"]["items"][0]
            assert item["source_record_id"] == "hs-contact-1"
            assert item["target_record_id"] == "CRM-CONTACT-1"
            assert item["identity_status"] == "identity_candidate_requires_review"
            assert item["matched_by"] == ["attributes.email"]
            assert item["target_provider_version"] == "2026-12-24T08:00:00"
            assert len(item["source_snapshot_hash"]) == 64
            assert len(item["target_snapshot_hash"]) == 64
            assert len(item["payload_hash"]) == 64
            assert len(item["profile_hash"]) == 64
            assert "UNIVERSAL_IDENTITY_REQUIRES_HUMAN_REVIEW" in item["conflict_codes"]
            assert "TARGET_SCHEMA_UNVERIFIED" in item["conflict_codes"]
            assert "UNIVERSAL_EXECUTION_NOT_ENABLED" in item["conflict_codes"]
            assert item["payload_preview"]["payload"] == {
                "email_id": "ADA@example.com",
                "first_name": "Ada",
                "last_name": "Lovelace",
            }

            operation_id = payload["operations"][0]["id"]
            preview_id = payload["preview_id"]

            execution = await client.post(
                f"/api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/operations/{operation_id}/execution-attempts",
                json={"mode": "execute"},
            )
            assert execution.status_code == 409
            assert "conflict-free operations" in execution.json()["detail"]

            # Re-running unchanged data creates a new preview but reuses the
            # same content-specific operation key and increments the ledger.
            replay = await client.post(url, json={
                "limit": 25,
                "target_schema": TARGET_SCHEMA,
            })
            assert replay.status_code == 201, replay.text
            assert replay.json()["operations"][0]["id"] == operation_id
            assert replay.json()["operations"][0]["seen_count"] == 2
            assert replay.json()["operations"][0]["status"] == "conflict"
            assert replay.json()["summary"]["preview_id"] != preview_id

            mismatch = await client.post(url, json={
                "limit": 25,
                "target_schema": {**TARGET_SCHEMA, "entity_type": "company"},
            })
            assert mismatch.status_code == 422

        async with factory() as session:
            assert await session.scalar(select(func.count()).select_from(WorkspaceSyncPayloadPreview)) == 2
            assert await session.scalar(select(func.count()).select_from(WorkspaceSyncOperation)) == 1
            assert await session.scalar(select(func.count()).select_from(WorkspaceSyncExecutionAttempt)) == 0
            assert await session.scalar(select(func.count()).select_from(WorkspaceSyncEvent)) == 4
            operation = await session.get(WorkspaceSyncOperation, __import__("uuid").UUID(operation_id))
            assert operation.preview_id is not None
            assert operation.status == "conflict"
            assert operation.seen_count == 2
            run = await session.get(WorkspaceSyncRun, run_id)
            assert run.status == "needs_review"
            source = await session.get(IntegrationConnection, source_id)
            target = await session.get(IntegrationConnection, target_id)
            assert source.sync_enabled is False
            assert target.sync_enabled is False
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_universal_safety_check_rejects_unsupported_provider_entity_pair(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        workspace = Workspace(name="Unsupported Safety", slug="unsupported-safety")
        session.add(workspace)
        await session.flush()
        source = IntegrationConnection(
            workspace_id=workspace.id, provider="example_crm_source",
            external_account_id="12345678", status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
        )
        target = IntegrationConnection(
            workspace_id=workspace.id, provider="generic_rest",
            external_account_id="unsupported.api.example", status="connected", capabilities_json={"sdk_entities": ["product", "contact", "company"], "sdk_capabilities": ["read"]},
        )
        member = WorkspaceMember(
            workspace_id=workspace.id, identity_provider="test-issuer",
            external_user_id="safety-owner", role="owner", status="active",
        )
        session.add_all([source, target, member])
        await session.flush()
        run = WorkspaceSyncRun(
            workspace_id=workspace.id,
            source_connection_id=source.id,
            target_connection_id=target.id,
            source_provider="example_crm_source",
            target_provider="generic_rest",
            entity_type="contact",
            mode="preview_only",
            status="needs_review",
            correlation_id="unsupported-safety-" + workspace.slug,
            requested_by="safety-owner",
        )
        session.add(run)
        await session.commit()
        workspace_id, run_id = workspace.id, run.id

    async def override_db():
        async with factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="safety-owner", issuer="test-issuer")

    app = FastAPI()
    app.include_router(safety_api.router)
    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                f"/api/v1/workspaces/{workspace_id}/sync/runs/{run_id}/universal-safety-checks",
                json={"limit": 10, "target_schema": TARGET_SCHEMA},
            )
            assert response.status_code == 409
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()