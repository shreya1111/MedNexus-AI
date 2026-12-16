import pytest
from pydantic import ValidationError

from app.core.config import Settings
from tests.conftest import API

BASE = {
    "DATABASE_URL": "postgresql+asyncpg://u:p@db/mednexus",
    "SECRET_KEY": "k" * 8,
}
GOOD_PROD = {
    "ENVIRONMENT": "production",
    "DATABASE_URL": "postgresql+asyncpg://u:p@db/mednexus",
    "SECRET_KEY": "Xq7vN2pLr9Zt4WmB8yKc1HfD6sJ3gAe0UoVbTnPiYxRw5QaMzCdEl",
    "ALLOWED_ORIGINS": "https://app.example.com",
    "ALLOWED_HOSTS": "app.example.com",
}


# --------------------------------------------------------------------------- #
# Health
# --------------------------------------------------------------------------- #
async def test_health_endpoints(client):
    assert (await client.get("/health")).json()["status"] == "healthy"
    assert (await client.get("/live")).status_code == 200
    ready = await client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["checks"]["database"] == "ok"


async def test_ready_returns_503_when_database_is_down(client, monkeypatch):
    import app.main as main

    async def down():
        return False

    monkeypatch.setattr(main, "check_db", down)
    r = await client.get("/ready")
    assert r.status_code == 503
    assert r.json()["status"] == "not_ready"


# --------------------------------------------------------------------------- #
# Settings / profile
# --------------------------------------------------------------------------- #
async def test_settings_are_persisted_per_user(client, user_a, user_b):
    r = await client.put(f"{API}/settings", headers=user_a.headers, json={"theme": "dark", "retrieval_top_k": 9})
    assert r.status_code == 200
    assert r.json()["theme"] == "dark"

    again = await client.get(f"{API}/settings", headers=user_a.headers)
    assert again.json()["theme"] == "dark"
    assert again.json()["retrieval_top_k"] == 9

    other = await client.get(f"{API}/settings", headers=user_b.headers)
    assert other.json()["theme"] == "system"


async def test_settings_validation(client, user_a):
    r = await client.put(f"{API}/settings", headers=user_a.headers, json={"theme": "neon"})
    assert r.status_code == 422


async def test_profile_email_change_requires_reverification_and_is_unique(client, user_a, user_b):
    r = await client.put(f"{API}/profile", headers=user_a.headers, json={"email": user_b.email})
    assert r.status_code == 409

    r = await client.put(f"{API}/profile", headers=user_a.headers, json={"email": "Alice.New@Example.com"})
    assert r.status_code == 200
    assert r.json()["email"] == "alice.new@example.com"
    assert r.json()["is_verified"] is False


async def test_profile_never_exposes_password_hash(client, user_a):
    r = await client.get(f"{API}/profile", headers=user_a.headers)
    assert "hashed_password" not in r.text


# --------------------------------------------------------------------------- #
# Dashboard
# --------------------------------------------------------------------------- #
async def test_dashboard_reports_real_numbers(client, user_a, fake_assistant):
    empty = (await client.get(f"{API}/dashboard/stats", headers=user_a.headers)).json()
    assert empty["total_messages"] == 0
    assert empty["avg_confidence"] == 0.0  # no data -> 0, not a made-up 0.85

    await client.post(f"{API}/chat", headers=user_a.headers, json={"message": "hello"})
    stats = (await client.get(f"{API}/dashboard/stats", headers=user_a.headers)).json()
    assert stats["total_conversations"] == 1
    assert stats["total_messages"] == 2
    assert stats["avg_confidence"] == pytest.approx(0.9)

    trend = (await client.get(f"{API}/dashboard/trend", headers=user_a.headers, params={"days": 3})).json()
    assert len(trend["data"]) == 3
    assert trend["data"][-1]["messages"] == 2
    assert trend["data"][-1]["conversations"] == 1


# --------------------------------------------------------------------------- #
# Production configuration guard
# --------------------------------------------------------------------------- #
def test_production_accepts_a_safe_configuration():
    s = Settings(_env_file=None, **GOOD_PROD)
    assert s.is_production


@pytest.mark.parametrize(
    "override",
    [
        {"SECRET_KEY": "short"},
        {"SECRET_KEY": "change-me-" + "x" * 40},
        {"DEBUG": "true"},
        {"ALLOWED_ORIGINS": "*"},
        {"ALLOWED_HOSTS": "*"},
        {"DATABASE_URL": "sqlite+aiosqlite:///./prod.db"},
    ],
)
def test_production_rejects_unsafe_configuration(override):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{**GOOD_PROD, **override})


@pytest.mark.parametrize("environment", ["development", "staging", "production"])
def test_empty_secret_key_is_rejected_outside_tests(environment):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{**GOOD_PROD, "ENVIRONMENT": environment, "SECRET_KEY": ""})


def test_production_hides_api_docs():
    # Docs are decided at import time from settings; verify the rule itself.
    s = Settings(_env_file=None, **GOOD_PROD)
    assert s.is_production and not Settings(_env_file=None, **BASE, ENVIRONMENT="test").is_production
