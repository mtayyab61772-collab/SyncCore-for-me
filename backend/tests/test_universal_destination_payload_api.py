import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import universal_destination_payloads as universal_destination_api
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.core.errors import install_safe_validation_error_handler
from app.database import get_db_session
from app.models import Base, Workspace, WorkspaceMember


@pytest.mark.asyncio
async def test_universal_destination_rule_approval_and_preview_are_workspace_scoped():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        workspace = Workspace(name="Universal Destination Workspace", slug="universal-destination-workspace")
        foreign = Workspace(name="Foreign Destination Workspace", slug="foreign-destination-workspace")
        session.add_all([workspace, foreign])
        await session.flush()
        session.add_all([
            WorkspaceMember(
                workspace_id=workspace.id,
                identity_provider="issuer",
                external_user_id="owner",
                role="owner",
                status="active",
            ),
            WorkspaceMember(
                workspace_id=foreign.id,
                identity_provider="issuer",
                external_user_id="foreign-owner",
                role="owner",
                status="active",
            ),
        ])
        await session.commit()
        workspace_id = workspace.id
        foreign_id = foreign.id

    async def override_db():
        async with factory() as session:
            yield session

    async def override_identity():
        return AuthenticatedIdentity(subject="owner", issuer="issuer")

    app = FastAPI()
    install_safe_validation_error_handler(app)
    app.include_router(universal_destination_api.router)
    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    canonical = {
        "entity_type": "contact",
        "schema_version": "1.0.0",
        "source": {"provider": "crm_alpha", "record_id": "contact-001"},
        "identifiers": {},
        "attributes": {"first_name": "Ada", "email": "ADA@example.com"},
    }
    target_schema = {
        "contract_id": "crm_beta.contact.v1",
        "version": "1.0.0",
        "entity_type": "contact",
        "fields": {
            "givenName": {"type": "string", "required": True},
            "emailAddress": {"type": "email", "required": True},
        },
        "required_fields": ["givenName", "emailAddress"],
    }

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            foreign_read = await client.get(
                f"/api/v1/workspaces/{foreign_id}/universal-sync/profiles/crm_beta/contact/rules"
            )
            assert foreign_read.status_code == 404

            listed = await client.get(
                f"/api/v1/workspaces/{workspace_id}/universal-sync/profiles/crm_beta/contact/rules"
            )
            assert listed.status_code == 200
            assert listed.json()["count"] == 0
            assert "attributes.email" in {
                field["path"] for field in listed.json()["canonical_fields"]
            }

            wrong_entity = await client.post(
                f"/api/v1/workspaces/{workspace_id}/universal-sync/profiles/crm_beta/contact/rules",
                json={"canonical_path": "product.sku", "target_path": "givenName"},
            )
            assert wrong_entity.status_code == 422

            unsafe_path = await client.post(
                f"/api/v1/workspaces/{workspace_id}/universal-sync/profiles/crm_beta/contact/rules",
                json={"canonical_path": "attributes.email", "target_path": "__proto__.token"},
            )
            assert unsafe_path.status_code == 422

            created_rules = []
            for source_path, target_path, transforms in (
                ("attributes.first_name", "givenName", ["trim"]),
                ("attributes.email", "emailAddress", ["trim", "lowercase"]),
            ):
                created = await client.post(
                    f"/api/v1/workspaces/{workspace_id}/universal-sync/profiles/crm_beta/contact/rules",
                    json={
                        "canonical_path": source_path,
                        "target_path": target_path,
                        "transforms": transforms,
                    },
                )
                assert created.status_code == 201, created.text
                assert created.json()["rule"]["approval_status"] == "pending"
                created_rules.append(created.json()["rule"]["id"])

            preview_url = (
                f"/api/v1/workspaces/{workspace_id}/universal-sync/payload-previews/crm_beta/contact"
            )
            pending_preview = await client.post(
                preview_url,
                json={"canonical": canonical, "target_schema": target_schema},
            )
            assert pending_preview.status_code == 200, pending_preview.text
            pending_result = pending_preview.json()["preview"]
            assert pending_result["status"] == "needs_review"
            assert pending_result["payload"] == {}
            assert pending_result["writes_performed"] == 0
            assert pending_result["execution_enabled"] is False
            pending_preview_id = pending_preview.json()["preview_id"]
            assert len(pending_preview.json()["preview_hash"]) == 64
            assert len(pending_preview.json()["target_schema_hash"]) == 64

            stored_pending = await client.get(
                f"/api/v1/workspaces/{workspace_id}/universal-sync/payload-previews/{pending_preview_id}"
            )
            assert stored_pending.status_code == 200, stored_pending.text
            assert stored_pending.json()["preview"]["status"] == "needs_review"
            assert stored_pending.json()["execution_enabled"] is False
            assert stored_pending.json()["writes_performed"] == 0
            assert "contact-001" not in str(stored_pending.json())

            foreign_detail = await client.get(
                f"/api/v1/workspaces/{foreign_id}/universal-sync/payload-previews/{pending_preview_id}"
            )
            assert foreign_detail.status_code == 404

            for rule_id in created_rules:
                approval = await client.post(
                    f"/api/v1/workspaces/{workspace_id}/universal-sync/profiles/crm_beta/contact/rules/{rule_id}/approval",
                    json={"approved": True, "note": "Reviewed against the workspace target schema."},
                )
                assert approval.status_code == 200, approval.text
                assert approval.json()["rule"]["approved"] is True

            ready_preview = await client.post(
                preview_url,
                json={"canonical": canonical, "target_schema": target_schema},
            )
            assert ready_preview.status_code == 200, ready_preview.text
            response = ready_preview.json()
            assert response["preview"]["status"] == "ready_for_review"
            assert response["preview"]["payload"] == {
                "givenName": "Ada",
                "emailAddress": "ada@example.com",
            }
            assert response["writes_performed"] == 0
            assert response["execution_enabled"] is False
            assert "has not been verified" in response["notice"]
            assert response["preview_id"] != pending_preview_id

            history_url = (
                f"/api/v1/workspaces/{workspace_id}/universal-sync/payload-previews"
            )
            history_page = await client.get(
                history_url,
                params={"provider": "crm_beta", "entity_type": "contact", "limit": 1},
            )
            assert history_page.status_code == 200, history_page.text
            assert history_page.json()["count"] == 1
            assert history_page.json()["has_more"] is True
            assert history_page.json()["items"][0]["writes_performed"] == 0

            full_history = await client.get(
                history_url,
                params={"provider": "crm_beta", "entity_type": "contact", "limit": 10},
            )
            assert full_history.status_code == 200
            assert full_history.json()["count"] == 2
            assert full_history.json()["has_more"] is False

            next_page = await client.get(
                history_url,
                params={"provider": "crm_beta", "entity_type": "contact", "limit": 1, "offset": 1},
            )
            assert next_page.status_code == 200
            assert next_page.json()["count"] == 1
            assert next_page.json()["has_more"] is False
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()