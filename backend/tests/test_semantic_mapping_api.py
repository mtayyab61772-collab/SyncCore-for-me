import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import semantic_mapping as semantic_api
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.database import get_db_session
from app.models import Base, Workspace, WorkspaceMember


@pytest.mark.asyncio
async def test_semantic_mapping_rules_are_workspace_scoped_and_audited():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    identity_state = {
        "identity": AuthenticatedIdentity(subject="owner-sub", issuer="test-issuer")
    }
    async with session_factory() as session:
        workspace = Workspace(name="Semantic Test", slug="semantic-test")
        session.add(workspace)
        await session.flush()
        session.add_all([
            WorkspaceMember(
                workspace_id=workspace.id,
                identity_provider="test-issuer",
                external_user_id="owner-sub",
                role="owner",
                status="active",
            ),
            WorkspaceMember(
                workspace_id=workspace.id,
                identity_provider="test-issuer",
                external_user_id="member-sub",
                role="member",
                status="active",
            ),
        ])
        await session.commit()
        workspace_id = str(workspace.id)

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return identity_state["identity"]

    app = FastAPI()
    app.include_router(semantic_api.router)
    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_current_identity] = override_identity

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            base = f"/api/v1/workspaces/{workspace_id}/semantic-mapping"

            concepts = await client.get(f"{base}/concepts")
            assert concepts.status_code == 200
            assert concepts.json()["count"] >= 16

            created = await client.post(
                f"{base}/rules?provider=shopify",
                json={
                    "entity_type": "product",
                    "source_path": "title",
                    "concept_id": "product.name",
                    "transforms": ["trim"],
                    "description": "Map Shopify title to canonical product name.",
                },
            )
            assert created.status_code == 201, created.text
            rule_id = created.json()["id"]
            assert created.json()["approval_status"] == "pending"

            identity_state["identity"] = AuthenticatedIdentity(
                subject="member-sub", issuer="test-issuer"
            )
            denied = await client.post(
                f"{base}/rules/{rule_id}/approval",
                json={"approved": True, "note": "Member approval attempt."},
            )
            assert denied.status_code == 403

            identity_state["identity"] = AuthenticatedIdentity(
                subject="owner-sub", issuer="test-issuer"
            )
            approved = await client.post(
                f"{base}/rules/{rule_id}/approval",
                json={"approved": True, "note": "Owner reviewed the mapping."},
            )
            assert approved.status_code == 200
            assert approved.json()["rule"]["approved"] is True
            assert approved.json()["rule"]["approval_status"] == "approved"

            second = await client.post(
                f"{base}/rules?provider=shopify",
                json={
                    "entity_type": "product",
                    "source_path": "variants[].sku",
                    "concept_id": "product.sku",
                    "transforms": ["trim"],
                    "description": "Map Shopify variant SKU.",
                },
            )
            assert second.status_code == 201, second.text

            rejected = await client.post(
                f"{base}/rules/{second.json()['id']}/approval",
                json={"approved": False, "note": "Rejected pending field review."},
            )
            assert rejected.status_code == 200
            assert rejected.json()["rule"]["approval_status"] == "rejected"

            rules = await client.get(f"{base}/rules?provider=shopify")
            assert rules.status_code == 200
            assert rules.json()["count"] == 2

            history = await client.get(f"{base}/approval-history")
            assert history.status_code == 200
            assert history.json()["count"] == 2
            assert {item["action"] for item in history.json()["items"]} == {
                "approved", "rejected"
            }

            schemas = await client.get(f"{base}/schemas?provider=shopify")
            assert schemas.status_code == 200
            assert schemas.json()["count"] == 0
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()
