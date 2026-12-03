"""Test setup: an in-memory SQLite database per test, shared by the app and the test code.

PostgreSQL schemas (`identity`, `core`, ...) are mapped to SQLite's default schema with
`schema_translate_map`. Migrations themselves are checked against real PostgreSQL (docs/setup.md).
"""

import os
import tempfile

os.environ["COOKIE_SECURE"] = "false"  # the test client talks plain http
os.environ["JWT_SECRET"] = "test-secret-not-for-production-0123456789"
# Uploaded media goes to a temp folder, never into the repository (tests override it again per test).
os.environ["MEDIA_DIR"] = tempfile.mkdtemp(prefix="arki-media-")

from collections.abc import AsyncIterator  # noqa: E402

import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import app.db.models  # noqa: E402,F401  (register all tables)
from app.core.deps import get_db  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.identity import service  # noqa: E402

ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "AdminPass123"
API = "/api/v1"


@pytest.fixture
async def sessionmaker() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    schemas = {t.schema: None for t in Base.metadata.tables.values() if t.schema}
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
        execution_options={"schema_translate_map": schemas},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def _override() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session

    app.dependency_overrides[get_db] = _override
    yield maker
    app.dependency_overrides.pop(get_db, None)
    await engine.dispose()


@pytest.fixture
async def db(sessionmaker) -> AsyncIterator[AsyncSession]:
    async with sessionmaker() as session:
        yield session


def make_client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")


@pytest.fixture
async def client(sessionmaker) -> AsyncIterator[AsyncClient]:
    async with make_client() as c:
        yield c


@pytest.fixture
async def admin(sessionmaker, client) -> AsyncClient:
    """A client logged in as a freshly created Super Admin."""
    async with sessionmaker() as session:
        await service.create_super_admin(
            session, email=ADMIN_EMAIL, password=ADMIN_PASSWORD, first_name="Super", last_name="Admin"
        )
    res = await client.post(
        f"{API}/public/auth/login", json={"login": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )
    assert res.status_code == 200, res.text
    return client


async def login(c: AsyncClient, login: str, password: str, **extra) -> dict:
    res = await c.post(f"{API}/public/auth/login", json={"login": login, "password": password, **extra})
    assert res.status_code == 200, res.text
    return res.json()
