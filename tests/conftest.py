"""Shared fixtures for endpoint-level tests.

Tests run against a dedicated `medscribe_test` database on the same Postgres
server the app already uses - never the real `medscribe` dev database, so
nothing here can touch or reset actual local data. The test database's schema
is (re)created per test via `Base.metadata.create_all` against the real
asyncpg driver, then truncated before the next test for isolation.
"""

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Enum as SAEnum
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.db import Base, get_db
from app.main import app
from app.models.admin_shared import AdminSharedBase
from app.services import admin_events
from tests.api.helpers import fake_storage  # noqa: F401 - shared fixture, registered here so pytest finds it

_TEST_DB_NAME = "medscribe_test"

# Tests never reach a paid or outward-facing service, whatever .env selects: no Claude,
# FLUX or news calls, and no real emails. A test that needs a provider patches it.
_MOCK_PROVIDERS = {
    "content_provider": "mock",
    "image_provider": "mock",
    "news_provider": "mock",
    "payment_provider": "mock",
    "social_provider": "mock",
    "email_provider": "mock",
}


@pytest.fixture(autouse=True)
def _mock_providers(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in _MOCK_PROVIDERS.items():
        monkeypatch.setattr(settings, name, value)
    # No background work outside the test's own database session.
    monkeypatch.setattr(settings, "prepare_week_on_sign_in", False)
    # Admin-panel events are written nowhere unless a test uses the test database
    # (db_session points them there), so a unit test can never reach the dev database.
    monkeypatch.setattr(admin_events, "_session_factory", None)
    # Plans are on, so the plan rules can be tested (test_beta_mode turns the beta back on).
    monkeypatch.setattr(settings, "beta_mode", False)
    # Features the web app switched off stay on here, so the code that still serves older
    # projects keeps its tests; test_switched_off_features.py turns them off again.
    monkeypatch.setattr(settings, "disabled_content_types", [])
    monkeypatch.setattr(settings, "all_content_type_enabled", True)
    monkeypatch.setattr(settings, "regenerate_all_enabled", True)
    # Generated carousel backgrounds go to in-memory storage, never the dev ./data folder.
    # (Tests that look at stored objects use the fake_storage fixture, which overrides this.)
    from tests.api.helpers import FakeStorageProvider

    memory = FakeStorageProvider()
    monkeypatch.setattr("app.services.carousel_generation.get_storage_provider", lambda: memory)
    # Rate limits and the AI allowance start from zero in every test (in-memory counts).
    from app.core import rate_limit

    monkeypatch.setattr(settings, "rate_limit_backend", "memory")
    monkeypatch.setattr(rate_limit, "_backend", rate_limit.MemoryBackend())


_LOCAL_DB_HOSTS = {"localhost", "127.0.0.1", "::1", "postgres"}  # "postgres": the docker-compose service


def _require_local_database() -> None:
    """Tests CREATE a database and wipe tables - never let that run against RDS or any
    other remote server, whatever .env happens to point at."""
    host = make_url(settings.database_url).host
    if host not in _LOCAL_DB_HOSTS:
        pytest.exit(
            f"Refusing to run tests against database host {host!r}: tests only run against a local "
            "Postgres. Set DATABASE_URL=postgresql+asyncpg://medscribe:medscribe@localhost:5432/medscribe "
            "(docker compose up -d postgres) and RDS_IAM_AUTH=false for the test run.",
            returncode=2,
        )


def _test_database_url():
    # Pass the URL object straight to create_async_engine rather than str()-ing it -
    # SQLAlchemy's URL.__str__ masks the password by default, which would otherwise
    # silently turn this into a real (broken) authentication attempt.
    return make_url(settings.database_url).set(database=_TEST_DB_NAME)


async def _ensure_test_database_exists() -> None:
    _require_local_database()
    # Postgres always ships a "postgres" maintenance database - connect to that (never
    # the app's own "medscribe" database) just to issue the CREATE DATABASE if needed.
    admin_url = make_url(settings.database_url).set(database="postgres")
    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            exists = await conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": _TEST_DB_NAME})
            if not exists:
                await conn.execute(text(f'CREATE DATABASE "{_TEST_DB_NAME}"'))
    finally:
        await admin_engine.dispose()


def _enum_types() -> dict[str, list[str]]:
    """Every PostgreSQL enum type the models use, with the values the models know."""
    types: dict[str, list[str]] = {}
    for table in Base.metadata.tables.values():
        for column in table.columns:
            if isinstance(column.type, SAEnum) and column.type.name:
                types[column.type.name] = list(column.type.enums)
    return types


_schema_rebuilt = False


@pytest_asyncio.fixture
async def test_engine() -> AsyncIterator[AsyncEngine]:
    global _schema_rebuilt
    await _ensure_test_database_exists()
    engine = create_async_engine(_test_database_url(), pool_pre_ping=True)
    async with engine.begin() as conn:
        # create_all never alters an existing table, so a column added since the test
        # database was made would be missing: rebuild the schema once per test run.
        if not _schema_rebuilt:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(AdminSharedBase.metadata.drop_all)
            _schema_rebuilt = True
        await conn.run_sync(Base.metadata.create_all)
        # The admin panel's tables (its migrations make them in a real database).
        await conn.run_sync(AdminSharedBase.metadata.create_all)
        # create_all skips enum types that already exist, so a value added since the test
        # database was created (as a migration would) has to be added here too.
        for name, values in _enum_types().items():
            for value in values:
                await conn.execute(text(f"ALTER TYPE {name} ADD VALUE IF NOT EXISTS '{value}'"))
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def db_session(test_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    async with test_engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            await conn.execute(table.delete())
        for table in AdminSharedBase.metadata.sorted_tables:
            await conn.execute(table.delete())

    session_factory = async_sessionmaker(test_engine, expire_on_commit=False, class_=AsyncSession)
    admin_events.use_session_factory(session_factory)
    async with session_factory() as session:
        yield session


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        # As app.core.db.get_db: a failed request keeps nothing it hadn't committed.
        try:
            yield db_session
        except Exception:
            await db_session.rollback()
            raise

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as http_client:
            yield http_client
    finally:
        app.dependency_overrides.clear()
