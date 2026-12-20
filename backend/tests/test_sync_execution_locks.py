import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models import Base, Workspace, IntegrationConnection, WorkspaceSyncExecutionTargetLock
from app.services.target_execution_lock import acquire_shopify_target_lock


@pytest.mark.asyncio
async def test_target_lock_reuses_row_for_same_product_and_separates_other_products():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as session:
            workspace = Workspace(name="Lock Workspace", slug="lock-workspace")
            session.add(workspace)
            await session.flush()
            target = IntegrationConnection(
                workspace_id=workspace.id,
                provider="shopify",
                external_account_id="lock.myshopify.com",
                status="connected",
            )
            session.add(target)
            await session.flush()
            first = await acquire_shopify_target_lock(
                session,
                workspace_id=workspace.id,
                target_connection_id=target.id,
                target_record_id="gid://shopify/Product/1",
            )
            await session.commit()

        async with sessions() as session:
            workspace = await session.scalar(select(Workspace).where(Workspace.slug == "lock-workspace"))
            target = await session.scalar(select(IntegrationConnection).where(
                IntegrationConnection.workspace_id == workspace.id
            ))
            reused = await acquire_shopify_target_lock(
                session,
                workspace_id=workspace.id,
                target_connection_id=target.id,
                target_record_id="gid://shopify/Product/1",
            )
            separate = await acquire_shopify_target_lock(
                session,
                workspace_id=workspace.id,
                target_connection_id=target.id,
                target_record_id="gid://shopify/Product/2",
            )
            assert reused.id == first.id
            assert separate.id != first.id
            rows = (await session.scalars(select(WorkspaceSyncExecutionTargetLock))).all()
            assert len(rows) == 2
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_target_lock_fails_closed_on_unsupported_database_dialect(monkeypatch):
    class UnsupportedDialect:
        name = "unknown_sql_backend"

    class UnsupportedBind:
        dialect = UnsupportedDialect()

    class Session:
        def get_bind(self):
            return UnsupportedBind()

    from app.services.target_execution_lock import TargetExecutionLockError

    with pytest.raises(TargetExecutionLockError, match="no verified atomic upsert"):
        await acquire_shopify_target_lock(
            Session(),
            workspace_id=__import__("uuid").uuid4(),
            target_connection_id=__import__("uuid").uuid4(),
            target_record_id="gid://shopify/Product/99",
        )