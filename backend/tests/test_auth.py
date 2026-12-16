import pytest

from app.core.limiter import limiter
from tests.conftest import API, PASSWORD, login, make_user, register


async def test_register_creates_patient(client):
    r = await register(client, "new@example.com")
    assert r.status_code == 201
    body = r.json()
    assert body["role"] == "patient"
    assert body["is_superuser"] is False
    assert "hashed_password" not in body and "password" not in body


@pytest.mark.parametrize("role", ["administrator", "doctor", "researcher"])
async def test_register_ignores_client_supplied_role(client, role):
    """Privilege escalation: a client must not be able to choose its own role."""
    r = await register(client, f"{role}@example.com", role=role)
    assert r.status_code == 201
    assert r.json()["role"] == "patient"
    assert r.json()["is_superuser"] is False


@pytest.mark.parametrize(
    "password", ["short1", "alllettersnodigits", "12345678901", "a" * 80 + "1"]
)
async def test_register_rejects_weak_passwords(client, password):
    r = await register(client, "weak@example.com", password=password)
    assert r.status_code == 422
    assert "error" in r.json()


async def test_register_duplicate_email_is_case_insensitive(client):
    assert (await register(client, "Case@Example.com")).status_code == 201
    r = await register(client, "case@example.com")
    assert r.status_code == 409


async def test_login_is_case_insensitive_and_returns_tokens(client):
    await register(client, "mixed@example.com")
    r = await login(client, "MIXED@example.com")
    assert r.status_code == 200
    assert {"access_token", "refresh_token", "token_type"} <= set(r.json())


async def test_login_failures_do_not_reveal_whether_account_exists(client):
    await register(client, "real@example.com")
    wrong_password = await login(client, "real@example.com", "WrongPassw0rd")
    unknown_user = await login(client, "ghost@example.com")
    assert wrong_password.status_code == unknown_user.status_code == 401
    assert wrong_password.json()["error"] == unknown_user.json()["error"]


async def test_protected_endpoint_without_token_is_401(client):
    r = await client.get(f"{API}/auth/me")
    assert r.status_code == 401
    assert r.headers.get("www-authenticate") == "Bearer"


async def test_refresh_token_cannot_be_used_as_access_token(client, user_a):
    headers = {"Authorization": f"Bearer {user_a.tokens['refresh_token']}"}
    assert (await client.get(f"{API}/auth/me", headers=headers)).status_code == 401


async def test_me_returns_current_user(client, user_a):
    r = await client.get(f"{API}/auth/me", headers=user_a.headers)
    assert r.status_code == 200
    assert r.json()["email"] == user_a.email


async def test_refresh_rotates_token_and_old_token_is_rejected(client, user_a):
    old = user_a.tokens["refresh_token"]
    r = await client.post(f"{API}/auth/refresh", json={"refresh_token": old})
    assert r.status_code == 200
    new = r.json()["refresh_token"]
    assert new != old

    replay = await client.post(f"{API}/auth/refresh", json={"refresh_token": old})
    assert replay.status_code == 401


async def test_refresh_token_reuse_revokes_the_whole_session_family(client, user_a):
    old = user_a.tokens["refresh_token"]
    new = (await client.post(f"{API}/auth/refresh", json={"refresh_token": old})).json()["refresh_token"]

    # Replaying the already-rotated token signals theft: the new token dies too.
    await client.post(f"{API}/auth/refresh", json={"refresh_token": old})
    r = await client.post(f"{API}/auth/refresh", json={"refresh_token": new})
    assert r.status_code == 401


async def test_logout_revokes_own_refresh_token(client, user_a):
    r = await client.post(
        f"{API}/auth/logout",
        headers=user_a.headers,
        json={"refresh_token": user_a.tokens["refresh_token"]},
    )
    assert r.status_code == 204
    r = await client.post(
        f"{API}/auth/refresh", json={"refresh_token": user_a.tokens["refresh_token"]}
    )
    assert r.status_code == 401


async def test_logout_cannot_revoke_another_users_token(client, user_a, user_b):
    # Bob submits Alice's refresh token to his own logout call.
    r = await client.post(
        f"{API}/auth/logout",
        headers=user_b.headers,
        json={"refresh_token": user_a.tokens["refresh_token"]},
    )
    assert r.status_code == 204
    # Alice's token still works.
    r = await client.post(
        f"{API}/auth/refresh", json={"refresh_token": user_a.tokens["refresh_token"]}
    )
    assert r.status_code == 200


async def test_password_change_revokes_refresh_tokens(client, user_a):
    r = await client.post(
        f"{API}/profile/password",
        headers=user_a.headers,
        json={"current_password": PASSWORD, "new_password": "BrandNewPassw0rd"},
    )
    assert r.status_code == 204

    r = await client.post(
        f"{API}/auth/refresh", json={"refresh_token": user_a.tokens["refresh_token"]}
    )
    assert r.status_code == 401
    assert (await login(client, user_a.email, "BrandNewPassw0rd")).status_code == 200
    assert (await login(client, user_a.email, PASSWORD)).status_code == 401


async def test_password_change_requires_correct_current_password(client, user_a):
    r = await client.post(
        f"{API}/profile/password",
        headers=user_a.headers,
        json={"current_password": "WrongPassw0rd", "new_password": "BrandNewPassw0rd"},
    )
    assert r.status_code == 422


async def test_login_is_rate_limited(client):
    limiter.enabled = True
    try:
        statuses = [(await login(client, "nobody@example.com")).status_code for _ in range(12)]
    finally:
        limiter.enabled = False
        limiter.reset()
    assert 429 in statuses
    assert statuses[0] == 401  # the first attempts are processed normally


async def test_error_responses_share_one_shape(client):
    r = await client.get(f"{API}/does-not-exist")
    assert r.status_code == 404
    body = r.json()
    assert set(body) == {"error", "details", "request_id"}
    assert r.headers["x-request-id"] == body["request_id"]


async def test_security_headers_present(client):
    r = await client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"
