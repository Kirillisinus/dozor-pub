"""Подключение к БД. Движок создаётся только при вызове, не при импорте."""

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from dozor.config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(settings.db_url, pool_pre_ping=True)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)
