"""Async engine and session management."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from pricewatch.config import settings
from pricewatch.core.models import Base

_engine = create_async_engine(
    settings.database_url,
    echo=False,
    pool_pre_ping=True,
    # SQLite + aiosqlite: a single writer, so serialise via a modest pool.
    connect_args={"timeout": 30} if settings.is_sqlite else {},
)

if settings.is_sqlite:

    @sa.event.listens_for(_engine.sync_engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record):  # pragma: no cover - driver glue
        cur = dbapi_conn.cursor()
        # WAL lets the API read while the scraper writes; without it the UI
        # stalls behind every ingest transaction.
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()


SessionLocal = async_sessionmaker(_engine, expire_on_commit=False, class_=AsyncSession)


def get_engine():
    return _engine


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """Transactional scope: commits on success, rolls back on error."""
    async with SessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency."""
    async with SessionLocal() as session:
        yield session


MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
BASELINE_REVISION = "0001_initial"


def _migrate(connection: sa.Connection) -> None:
    """Bring the schema to the latest Alembic revision.

    - fresh database: create every table, then mark it as up to date
    - database from before migrations ran at startup: mark it as the
      baseline, then apply everything after it
    - otherwise: apply pending migrations
    """
    from alembic import command
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.attributes["connection"] = connection

    tables = set(sa.inspect(connection).get_table_names())
    if "alembic_version" not in tables:
        if "sources" not in tables:
            Base.metadata.create_all(connection)
            command.stamp(cfg, "head")
            return
        command.stamp(cfg, BASELINE_REVISION)
    command.upgrade(cfg, "head")
    # Safety net for a table added to the models without a migration.
    Base.metadata.create_all(connection)


async def init_db() -> None:
    """Create or upgrade the schema on startup, so neither a fresh clone nor an
    existing install needs a manual migration step."""
    async with _engine.begin() as conn:
        await conn.run_sync(_migrate)


def secure_storage_permissions() -> None:
    """Keep local credentials, history, and backups private on multi-user hosts."""
    with suppress(OSError):
        settings.data_dir.chmod(0o700)
    if settings.is_sqlite:
        database = get_engine().url.database
        if database:
            db_path = Path(database)
            for path in (db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm")):
                with suppress(OSError):
                    path.chmod(0o600)
    backups = settings.data_dir / "backups"
    with suppress(OSError):
        backups.chmod(0o700)
    if backups.is_dir():
        for backup in backups.glob("*.db"):
            with suppress(OSError):
                backup.chmod(0o600)


async def dispose_engine() -> None:
    await _engine.dispose()
