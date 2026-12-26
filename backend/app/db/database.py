"""
Async SQLAlchemy engine/session setup. SQLite by default for easy local
running; point DATABASE_URL at Postgres in production (e.g.
postgresql+asyncpg://...).
"""
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings

_settings = get_settings()

engine = create_async_engine(_settings.database_url, echo=False, future=True)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


class Base(DeclarativeBase):
    pass


async def init_db() -> None:
    from app.db import models  # noqa: F401  (ensure models are registered)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_add_missing_columns)


def _add_missing_columns(conn) -> None:
    """create_all never alters existing tables, so add new columns here."""
    columns = {c["name"] for c in inspect(conn).get_columns("cases")}
    if "case_form_json" not in columns:
        conn.execute(text("ALTER TABLE cases ADD COLUMN case_form_json TEXT"))
    if "owner_uid" not in columns:
        conn.execute(text("ALTER TABLE cases ADD COLUMN owner_uid VARCHAR(128)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_cases_owner_uid ON cases (owner_uid)"))


async def get_session() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        yield session
