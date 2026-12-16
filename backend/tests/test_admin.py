from sqlalchemy import select

from app.database import models
from app.database.session import AsyncSessionLocal
from tests.conftest import API, login, make_user, register


async def test_admin_endpoints_reject_regular_users(client, user_a):
    for path in ("/admin/users", "/admin/stats", "/admin/health", "/admin/logs", "/dashboard/stats/all"):
        r = await client.get(f"{API}{path}", headers=user_a.headers)
        assert r.status_code == 403, path


async def test_admin_endpoints_reject_anonymous(client):
    assert (await client.get(f"{API}/admin/users")).status_code == 401


async def test_admin_can_list_users_and_stats(client, admin, user_a):
    r = await client.get(f"{API}/admin/users", headers=admin.headers)
    assert r.status_code == 200
    emails = {u["email"] for u in r.json()["users"]}
    assert {"admin@example.com", user_a.email} <= emails

    assert (await client.get(f"{API}/admin/stats", headers=admin.headers)).status_code == 200


async def test_admin_health_reports_real_database_status(client, admin):
    r = await client.get(f"{API}/admin/health", headers=admin.headers)
    assert r.status_code == 200
    body = r.json()
    assert body["database"] == "healthy"
    assert body["status"] in {"healthy", "degraded"}


async def test_invalid_role_is_a_validation_error_not_a_500(client, admin, user_a):
    me = (await client.get(f"{API}/auth/me", headers=user_a.headers)).json()
    r = await client.put(
        f"{API}/admin/users/{me['id']}", headers=admin.headers, json={"role": "emperor"}
    )
    assert r.status_code == 422

    r = await client.get(f"{API}/admin/users", headers=admin.headers, params={"role": "emperor"})
    assert r.status_code == 422


async def test_admin_can_change_role(client, admin, user_a):
    me = (await client.get(f"{API}/auth/me", headers=user_a.headers)).json()
    r = await client.put(
        f"{API}/admin/users/{me['id']}", headers=admin.headers, json={"role": "doctor"}
    )
    assert r.status_code == 200
    assert r.json()["role"] == "doctor"
    assert r.json()["is_superuser"] is False


async def test_deactivating_a_user_ends_their_sessions(client, admin, user_a):
    me = (await client.get(f"{API}/auth/me", headers=user_a.headers)).json()
    r = await client.put(
        f"{API}/admin/users/{me['id']}", headers=admin.headers, json={"is_active": False}
    )
    assert r.status_code == 200

    assert (await client.get(f"{API}/auth/me", headers=user_a.headers)).status_code == 401
    refresh = await client.post(
        f"{API}/auth/refresh", json={"refresh_token": user_a.tokens["refresh_token"]}
    )
    assert refresh.status_code == 401
    assert (await login(client, user_a.email)).status_code == 401


async def test_admin_cannot_delete_or_deactivate_self(client, admin):
    me = (await client.get(f"{API}/auth/me", headers=admin.headers)).json()
    assert (await client.delete(f"{API}/admin/users/{me['id']}", headers=admin.headers)).status_code == 422
    r = await client.put(
        f"{API}/admin/users/{me['id']}", headers=admin.headers, json={"is_active": False}
    )
    assert r.status_code == 422


async def test_superusers_cannot_be_deleted_via_api(client, admin):
    from tests.conftest import promote_to_superuser

    await register(client, "second-admin@example.com")
    await promote_to_superuser("second-admin@example.com")
    async with AsyncSessionLocal() as s:
        other = (
            await s.execute(select(models.User).where(models.User.email == "second-admin@example.com"))
        ).scalar_one()
    assert (await client.delete(f"{API}/admin/users/{other.id}", headers=admin.headers)).status_code == 422


async def test_deleting_a_user_removes_their_data_and_files(client, admin):
    headers, _ = await make_user(client, "victim@example.com")
    up = await client.post(
        f"{API}/documents/upload",
        headers=headers,
        files={"file": ("note.txt", b"some medical note text", "text/plain")},
    )
    assert up.status_code == 201
    victim = (await client.get(f"{API}/auth/me", headers=headers)).json()

    async with AsyncSessionLocal() as s:
        doc = (await s.execute(select(models.Document))).scalar_one()
        stored = doc.file_path
    from pathlib import Path

    assert Path(stored).exists()

    assert (await client.delete(f"{API}/admin/users/{victim['id']}", headers=admin.headers)).status_code == 204
    assert not Path(stored).exists()
    async with AsyncSessionLocal() as s:
        assert (await s.execute(select(models.Document))).first() is None
        assert (await s.execute(select(models.RefreshToken).where(models.RefreshToken.user_id == victim["id"]))).first() is None


async def test_usage_is_logged_for_authenticated_requests(client, admin, user_a):
    import asyncio

    await client.get(f"{API}/documents/stats", headers=user_a.headers)
    await asyncio.sleep(0.2)  # usage rows are written in a background task

    r = await client.get(f"{API}/admin/logs", headers=admin.headers, params={"endpoint": "documents"})
    assert r.status_code == 200
    logs = r.json()["logs"]
    assert any(
        entry["user_email"] == user_a.email and entry["endpoint"].endswith("/documents/stats")
        for entry in logs
    )
