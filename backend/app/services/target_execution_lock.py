"""Transaction-scoped, workspace-aware target-product execution locks.

PostgreSQL uses a unique lock row plus SELECT FOR UPDATE. The row is permanent
but the database lock is held only by the current transaction, so process
termination automatically releases it without an expiring application lease.
"""
from __future__ import annotations

from uuid import uuid4, UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.models import WorkspaceSyncExecutionTargetLock


class TargetExecutionLockError(RuntimeError):
    """A target-product mutex could not be acquired."""


async def acquire_shopify_target_lock(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    target_connection_id: UUID,
    target_record_id: str,
) -> WorkspaceSyncExecutionTargetLock:
    """Acquire a per-target row lock and keep it until the caller commits/rolls back."""
    values = {
        "id": uuid4(),
        "workspace_id": workspace_id,
        "target_connection_id": target_connection_id,
        "target_record_id": target_record_id,
    }
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        statement = pg_insert(WorkspaceSyncExecutionTargetLock).values(**values).on_conflict_do_nothing(
            index_elements=["workspace_id", "target_connection_id", "target_record_id"]
        )
        await session.execute(statement)
    elif dialect == "sqlite":
        statement = sqlite_insert(WorkspaceSyncExecutionTargetLock).values(**values).on_conflict_do_nothing(
            index_elements=["workspace_id", "target_connection_id", "target_record_id"]
        )
        await session.execute(statement)
    else:
        raise TargetExecutionLockError(
            "This database dialect has no verified atomic upsert implementation for target execution locks."
        )

    row = await session.scalar(select(WorkspaceSyncExecutionTargetLock).where(
        WorkspaceSyncExecutionTargetLock.workspace_id == workspace_id,
        WorkspaceSyncExecutionTargetLock.target_connection_id == target_connection_id,
        WorkspaceSyncExecutionTargetLock.target_record_id == target_record_id,
    ).with_for_update())
    if row is None:
        raise TargetExecutionLockError("Shopify target execution lock could not be acquired.")
    return row