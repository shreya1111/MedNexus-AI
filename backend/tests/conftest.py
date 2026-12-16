"""
Shared test fixtures.

The environment is configured *before* the application is imported, so the app
uses a throw-away SQLite database and upload directory and never touches
``backend/.env`` or real data.
"""

import asyncio
import os
import shutil
import sys
import tempfile
import uuid
from pathlib import Path
from types import SimpleNamespace

_TMP = Path(tempfile.mkdtemp(prefix="mednexus-test-"))

os.environ.update(
    {
        "ENVIRONMENT": "test",
        "DATABASE_URL": f"sqlite+aiosqlite:///{(_TMP / 'test.db').as_posix()}",
        "SECRET_KEY": "test-only-secret-key-0123456789-abcdefghijklmnopqrstuvwxyz",
        "UPLOAD_DIR": str(_TMP / "uploads"),
        "SAMBANOVA_API_KEY": "",
        "BCRYPT_ROUNDS": "4",  # fast hashing for tests
        "LOG_LEVEL": "WARNING",
        "LOG_FORMAT": "text",
        "ALLOWED_EXTENSIONS": "pdf,txt,md",
        "MAX_UPLOAD_SIZE": str(1024 * 1024),  # 1MB keeps the size test fast
    }
)

# Make `import app` work when pytest is started from the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core.limiter import limiter  # noqa: E402
from app.database import models  # noqa: E402
from app.database.base import Base  # noqa: E402
from app.database.session import AsyncSessionLocal, engine  # noqa: E402
import app.main as main_module  # noqa: E402
from app.main import app  # noqa: E402
from app.services import chat_service  # noqa: E402

API = "/api/v1"
PASSWORD = "Str0ngPassw0rd"


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest_asyncio.fixture(autouse=True)
async def _database():
    """A fresh schema for every test."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    limiter.reset()
    shutil.rmtree(os.environ["UPLOAD_DIR"], ignore_errors=True)
    yield
    # Let fire-and-forget usage-log writes finish before the event loop closes.
    pending = list(main_module._background_tasks)
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    chat_service.reset_assistant()


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def register(client, email: str, password: str = PASSWORD, **extra):
    return await client.post(
        f"{API}/auth/register",
        json={"email": email, "full_name": "Test User", "password": password, **extra},
    )


async def login(client, email: str, password: str = PASSWORD):
    return await client.post(f"{API}/auth/login", json={"email": email, "password": password})


async def make_user(client, email: str):
    """Register + log in. Returns (auth headers, token response body)."""
    r = await register(client, email)
    assert r.status_code == 201, r.text
    r = await login(client, email)
    assert r.status_code == 200, r.text
    body = r.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body


async def promote_to_superuser(email: str):
    async with AsyncSessionLocal() as s:
        user = (await s.execute(select(models.User).where(models.User.email == email))).scalar_one()
        user.is_superuser = True
        user.role = models.UserRole.ADMINISTRATOR
        await s.commit()


@pytest_asyncio.fixture
async def user_a(client):
    headers, body = await make_user(client, "alice@example.com")
    return SimpleNamespace(email="alice@example.com", headers=headers, tokens=body)


@pytest_asyncio.fixture
async def user_b(client):
    headers, body = await make_user(client, "bob@example.com")
    return SimpleNamespace(email="bob@example.com", headers=headers, tokens=body)


@pytest_asyncio.fixture
async def admin(client):
    await register(client, "admin@example.com")
    await promote_to_superuser("admin@example.com")
    r = await login(client, "admin@example.com")
    body = r.json()
    return SimpleNamespace(
        email="admin@example.com",
        headers={"Authorization": f"Bearer {body['access_token']}"},
        tokens=body,
    )


class FakeAssistant:
    """Stand-in for the RAG assistant (no network, no vector DB)."""

    def __init__(self, answer: str = "Hello from the fake assistant."):
        self.answer = answer
        self.calls = []
        self.cleared = []
        self.error = None

    def start_conversation(self, session_id=None):
        return session_id or str(uuid.uuid4())

    def ask(self, query, conversation_history=None, session_id=None, template_name=None, **_):
        self.calls.append({"query": query, "session_id": session_id, "history": conversation_history})
        return SimpleNamespace(
            query=query,
            answer=self.answer,
            confidence=0.9,
            latency_ms=12.5,
            citations=[],
            followup_questions=["Anything else?"],
            token_usage={"total": 42},
            safety_check=SimpleNamespace(category="safe"),
            error=self.error,
        )

    def clear_conversation(self, session_id):
        self.cleared.append(session_id)


@pytest.fixture
def fake_assistant():
    fake = FakeAssistant()
    chat_service._assistant = fake
    yield fake
    chat_service._assistant = None
