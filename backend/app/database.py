[Reading 41 lines from start (total: 41 lines, 0 remaining)]

from collections.abc import AsyncIterator

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings

settings = get_settings()

engine = (
    create_async_engine(settings.database_url, pool_pre_ping=True)
    if settings.database_url
    else None
)

session_factory = (
    async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    if engine
    else None
)


async def init_db() -> None:
    if engine is None:
        raise RuntimeError("DATABASE_URL is not configured.")
    from app.models import Base

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)


async def close_db() -> None:
    if engine is not None:
        await engine.dispose()


async def get_db_session() -> AsyncIterator[AsyncSession]:
    if session_factory is None:
        raise HTTPException(status_code=503, detail="Database is not configured.")
    async with session_factory() as session:
        yield session
