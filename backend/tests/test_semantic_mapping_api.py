import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import main
from app.api import semantic_mapping as semantic_api
from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.database import get_db_session
from app.models import Base, SemanticSchemaSnapshot, Workspace, WorkspaceMember


class FakeShopifyConnector:
    async def get_products(self, first=25):
        return {
            "items": [{
                "external_id": "gid://shopify/Product/123",
                "title": "Confidential Test Product",
                "total_inventory": 27,
                "variants": [{
                    "id": "gid://shopify/ProductVariant/456",
                    "sku": "PRIVATE-SKU-456",
                    "price": "199.00",
                }],
            }],
            "count": 1,
            "has_next_page": False,
        }


@pytest.mark.asyncio
async def test_semantic_mapping_discovery_persistence_preview_and_approval(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    identity_state = {"identity": AuthenticatedIdentity(subject="owner-sub", issuer="test-issuer")}
    async with session_factory() as session:
        workspace = Workspace(name="Semantic Test", slug="semantic-test")
        session.add(workspace)
        await session.flush()
        session.add_all([
            WorkspaceMember(
                workspace_id=workspace.id, identity_provider="test-issuer",
                external_user_id="owner-sub", role="owner", status="active",
            ),
            WorkspaceMember(
                workspace_id=workspace.id, identity_provider="test-issuer",
                external_user_id="member-sub", role="member", status="active",
            ),
        ])
        await session.commit()
        workspace_id = str(workspace.id)

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_identity():
        return identity_state["identity"]

    monkeypatch.setattr(
        semantic_api, "get_settings",
        lambda: type("Settings", (), {"shopify_is_configured": True, "sap_is_configured": False})(),
    )
    monkeypatch.setattr(semantic_api, "shopify_connector", FakeShopifyConnector())
    main.app.dependency_overrides[get_db_session] = override_db
    main.app.dependency_overrides[get_current_identity] = override_identity

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app),
            base_url="http://test",
        ) as client:
            base = f"/api/v1/workspaces/{workspace_id}/semantic-mapping"

            concepts = await client.get(f"{base}/concepts")
            assert concepts.status_code == 200
            assert concepts.json()["count"] >= 16

            discovery = await client.post(f"{base}/discover/shopify")
            assert discovery.status_code == 201, discovery.text
            snapshot = discovery.json()["snapshot"]
            assert snapshot["provider"] == "shopify"
            assert snapshot["sample_count"] == 1
            paths = {field["path"] for field in snapshot["schema"]["fields"]}
            assert "external_id" in paths
            assert "title" in paths
            assert "variants[].sku" in paths
            schema_text = str(snapshot["schema"])
            assert "Confidential Test Product" not in schema_text
            assert "PRIVATE-SKU-456" not in schema_text

            rules_response = await client.get(f"{base}/rules?provider=shopify")
            assert rules_response.status_code == 200
            rules = rules_response.json()["items"]
            inventory_rule = next(rule for rule in rules if rule["source_path"] == "total_inventory")
            assert inventory_rule["approved"] is False

            # An ordinary workspace member cannot approve a mapping rule.
            identity_state["identity"] = AuthenticatedIdentity(subject="member-sub", issuer="test-issuer")
            denied = await client.post(
                f"{base}/rules/{inventory_rule['id']}/approval",
                json={"approved": True, "note": "Member attempt"},
            )
            assert denied.status_code == 403

            # The workspace owner can approve it, with an append-only audit entry.
            identity_state["identity"] = AuthenticatedIdentity(subject="owner-sub", issuer="test-issuer")
            approved = await client.post(
                f"{base}/rules/{inventory_rule['id']}/approval",
                json={"approved": True, "note": "Confirmed for this workspace's inventory policy."},
            )
            assert approved.status_code == 200
            assert approved.json()["rule"]["approved"] is True
            assert approved.json()["rule"]["approval_status"] == "approved"

            custom = await client.post(
                f"{base}/rules?provider=shopify",
                json={
                    "source_path": "unused.description",
                    "concept_id": "product.description",
                    "transforms": ["trim"],
                    "description": "Custom pending mapping used to verify rejection history.",
                },
            )
            assert custom.status_code == 201, custom.text
            assert custom.json()["approval_status"] == "pending"

            rejected = await client.post(
                f"{base}/rules/{custom.json()['id']}/approval",
                json={"approved": False, "note": "Rejected during approval workflow test."},
            )
            assert rejected.status_code == 200
            assert rejected.json()["rule"]["approval_status"] == "rejected"

            history = await client.get(f"{base}/approval-history")
            assert history.status_code == 200
            assert history.json()["count"] == 2
            assert {item["action"] for item in history.json()["items"]} == {"approved", "rejected"}

            preview = await client.post(f"{base}/preview/shopify?limit=5")
            assert preview.status_code == 200, preview.text
            payload = preview.json()
            assert payload["summary"]["records_reviewed"] == 1
            assert payload["summary"]["ready"] == 1
            canonical = payload["items"][0]["canonical"]
            assert canonical["product"]["name"] == "Confidential Test Product"
            assert canonical["identifiers"]["shopify_product_id"] == "gid://shopify/Product/123"
            assert canonical["inventory"]["on_hand"]["value"] == "27"
            assert payload["writes_performed"] == 0

            schemas = await client.get(f"{base}/schemas?provider=shopify")
            assert schemas.status_code == 200
            assert schemas.json()["count"] == 1
    finally:
        main.app.dependency_overrides.pop(get_db_session, None)
        main.app.dependency_overrides.pop(get_current_identity, None)
        await engine.dispose()