import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable

from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from nexora.core.config import get_settings


class Base(DeclarativeBase):
    """Base ORM declarative class for all Nexora Wallet tables."""


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        settings = get_settings()
        _engine = create_async_engine(
            settings.database_url,
            echo=settings.db_echo,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_pre_ping=True,
            pool_recycle=1800,
        )
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
    return _session_factory


def configure_database(database_url: str | None = None) -> None:
    """Reconfigure engine and session factory (used by tests or dynamic overrides)."""
    global _engine, _session_factory
    if _engine is not None:
        # Caller should dispose async engine prior if needed
        _engine = None
    _session_factory = None
    settings = get_settings()
    url = database_url or settings.database_url
    _engine = create_async_engine(
        url,
        echo=settings.db_echo,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
    )
    _session_factory = async_sessionmaker(
        bind=_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


async def dispose_database() -> None:
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
    _session_factory = None


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        yield session


async def run_with_deadlock_retry[T](
    fn: Callable[[], Awaitable[T]],
    max_attempts: int = 3,
    base_delay: float = 0.03,
) -> T:
    """Retry transient PostgreSQL deadlock/serialization failures safely."""
    for attempt in range(1, max_attempts + 1):
        try:
            return await fn()
        except (DBAPIError, OperationalError) as exc:
            msg = str(exc).lower()
            is_retryable = (
                "deadlock detected" in msg
                or "could not serialize access" in msg
                or "40p01" in msg
                or "40001" in msg
            )
            if not is_retryable or attempt >= max_attempts:
                raise
            await asyncio.sleep(base_delay * attempt)
    raise RuntimeError("Unreachable deadlock retry state")
