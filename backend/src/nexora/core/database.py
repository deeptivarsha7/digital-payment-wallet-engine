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

from nexora.core.config import Settings, get_settings
from nexora.core.exceptions import ServiceUnavailableError


class Base(DeclarativeBase):
    """Base ORM declarative class for all Nexora Wallet tables."""


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def _build_engine(url: str, settings: Settings) -> AsyncEngine:
    kwargs: dict = {
        "echo": settings.db_echo,
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
        "pool_pre_ping": True,
        "pool_recycle": 1800,
    }
    if url.startswith("postgresql+asyncpg"):
        kwargs["connect_args"] = {
            "server_settings": {
                "lock_timeout": str(settings.db_lock_timeout_ms),
                "statement_timeout": str(settings.db_statement_timeout_ms),
                "idle_in_transaction_session_timeout": str(settings.db_idle_in_transaction_timeout_ms),
            }
        }
    return create_async_engine(url, **kwargs)


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        settings = get_settings()
        _engine = _build_engine(settings.database_url, settings)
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
        _engine = None
    _session_factory = None
    settings = get_settings()
    url = database_url or settings.database_url
    _engine = _build_engine(url, settings)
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
            is_lock_timeout = "lock timeout" in msg or "55p03" in msg
            is_retryable = (
                "deadlock detected" in msg
                or "could not serialize access" in msg
                or "40p01" in msg
                or "40001" in msg
                or is_lock_timeout
            )
            if not is_retryable:
                raise
            if attempt >= max_attempts:
                if is_lock_timeout:
                    raise ServiceUnavailableError(
                        code="RETRYABLE_DB_CONTENTION",
                        message="Database lock contention timeout; retry shortly.",
                    ) from exc
                raise
            await asyncio.sleep(base_delay * attempt)
    raise RuntimeError("Unreachable deadlock retry state")
