import httpx
import pytest
from uuid import uuid4

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import semantic_mapping as semantic_api
from app.api import universal_mapping as universal_api
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.core.errors import install_safe_validation_error_handler
from app.database import get_db_session
from app.models import Base, SemanticMappingRuleRecord, Workspace, WorkspaceMember


@pytest.mark.asyncio
async def test_universal_catalog_and_preview_are_workspace_scoped_and_rule_approved():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        workspace = Workspace(name="CRM Mapping Workspace", slug="crm-mapping-workspace")
        foreign = Workspace(name="Foreign CRM Workspace", slug="foreign-crm-workspace")
        session.add_all([workspace, foreign])
        await session.flush()
        session.add_all([
            WorkspaceMember(
                workspace_id=workspace.id, identity_provider="issuer",
                external_user_id="admin", role="owner", status="active",
            ),
            WorkspaceMember(
                workspace_id=foreign.id, identity_provider="issuer",
                external_user_id="other", role="owner", status="active",
            ),
            SemanticMappingRuleRecord(
                workspace_id=workspace.id,
                provider="crm_x",
                entity_type="contact",
                source_path="Email",
                concept_id="contact.email",
                transforms_json=["trim", "lowercase"],
                approved=True,
                approval_status="approved",
                version=1,
                created_by="admin",
            ),
            SemanticMappingRuleRecord(
                workspace_id=workspace.id,
                provider="crm_x",
                entity_type="contact",
                source_path="Title",
                concept_id="contact.job_title",
                transforms_json=["trim"],
                approved=False,
                approval_status="pending",
                version=1,
                created_by="admin",
            ),
            SemanticMappingRuleRecord(
                workspace_id=foreign.id,
                provider="crm_x",
                entity_type="contact",
                source_path="Phone",
                concept_id="contact.phone",
                transforms_json=["trim"],
                approved=True,
                approval_status="approved",
                version=1,
                created_by="other",
            ),
        ])
        await session.commit()
        workspace_id = workspace.id

    async def override_db():
        async with factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="admin", issuer="issuer")

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(universal_api.router)
    app.include_router(semantic_api.router)
    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            catalog = await client.get(
                f"/api/v1/workspaces/{workspace_id}/universal-mapping/catalog"
            )
            assert catalog.status_code == 200
            assert catalog.json()["count"] == 18
            assert catalog.json()["provider_neutral"] is True
            catalog_keys = {item["entity_type"] for item in catalog.json()["items"]}
            assert {"contact", "sales_order", "warehouse", "invoice", "payment"}.issubset(catalog_keys)

            discovered = await client.post(
                f"/api/v1/workspaces/{workspace_id}/universal-mapping/discover/crm_x/contact",
                json={"records": [
                    {"FirstName": "Ada", "Email": "secret@example.com", "Score": 99},
                    {"FirstName": "Grace", "Email": "other@example.com", "Score": 100},
                ]},
            )
            assert discovered.status_code == 201, discovered.text
            snapshot = discovered.json()["snapshot"]
            assert snapshot["entity_type"] == "contact"
            assert snapshot["sample_count"] == 2
            assert snapshot["source_metadata"]["record_values_persisted"] is False
            assert "secret@example.com" not in str(snapshot)
            assert "FirstName" in [item["path"] for item in snapshot["schema"]["fields"]]
            schema_list = await client.get(
                f"/api/v1/workspaces/{workspace_id}/universal-mapping/schemas?provider=crm_x&entity_type=contact"
            )
            assert schema_list.status_code == 200
            assert schema_list.json()["count"] == 1
            assert "secret@example.com" not in str(schema_list.json())

            preview = await client.post(
                f"/api/v1/workspaces/{workspace_id}/universal-mapping/preview/crm_x/contact",
                json={
                    "source_record_id": "crm-contact-1",
                    "source_record": {
                        "Id": "crm-contact-1",
                        "Email": " USER@EXAMPLE.COM ",
                        "Title": "  Director  ",
                        "Phone": "+1-555-0100",
                    },
                },
            )
            assert preview.status_code == 200, preview.text
            payload = preview.json()
            mapping = payload["mapping"]
            assert mapping["status"] == "needs_review"
            assert mapping["canonical"]["attributes"]["email"] == "user@example.com"
            assert "job_title" not in mapping["canonical"]["attributes"]
            assert "phone" not in mapping["canonical"]["attributes"]
            assert mapping["writes_performed"] == 0
            assert payload["rules_evaluated"] == 2
            assert payload["rules_applied"] == 1
            assert any(issue["code"] == "RULE_PENDING_APPROVAL" for issue in mapping["issues"])

            create_rule = await client.post(
                f"/api/v1/workspaces/{workspace_id}/semantic-mapping/rules?provider=crm_x",
                json={
                    "entity_type": "contact",
                    "source_path": "FirstName",
                    "concept_id": "contact.first_name",
                    "transforms": ["trim"],
                    "description": "CRM first name mapping",
                },
            )
            assert create_rule.status_code == 201, create_rule.text
            created = create_rule.json()
            assert created["entity_type"] == "contact"
            assert created["approval_status"] == "pending"

            wrong_entity = await client.post(
                f"/api/v1/workspaces/{workspace_id}/semantic-mapping/rules?provider=crm_x",
                json={
                    "entity_type": "contact",
                    "source_path": "AccountName",
                    "concept_id": "company.name",
                    "transforms": ["trim"],
                },
            )
            assert wrong_entity.status_code == 422

            approval = await client.post(
                f"/api/v1/workspaces/{workspace_id}/semantic-mapping/rules/{created['id']}/approval",
                json={"approved": True, "note": "Reviewed CRM source field semantics."},
            )
            assert approval.status_code == 200
            assert approval.json()["rule"]["approved"] is True

            preview_after_approval = await client.post(
                f"/api/v1/workspaces/{workspace_id}/universal-mapping/preview/crm_x/contact",
                json={
                    "source_record": {
                        "FirstName": " Ada ",
                        "Email": "ada@example.com",
                        "Title": "Director",
                    },
                },
            )
            assert preview_after_approval.status_code == 200
            mapped = preview_after_approval.json()["mapping"]
            assert mapped["canonical"]["attributes"]["first_name"] == "Ada"
            assert mapped["canonical"]["attributes"]["email"] == "ada@example.com"
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()