from sqlalchemy import select

from app import cli
from app.database import models
from app.database.session import AsyncSessionLocal
from tests.conftest import PASSWORD, login, register


async def test_create_superuser_then_login_and_use_admin_api(client):
    msg = await cli.create_superuser("Root@Example.com", "Root", PASSWORD)
    assert "Created" in msg

    r = await login(client, "root@example.com")
    assert r.status_code == 200
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.get("/api/v1/admin/stats", headers=headers)).status_code == 200


async def test_create_superuser_promotes_existing_account(client):
    await register(client, "promote@example.com")
    msg = await cli.create_superuser("promote@example.com", "Ignored", "An0therPassw0rd")
    assert "Updated" in msg

    async with AsyncSessionLocal() as s:
        user = (await s.execute(select(models.User).where(models.User.email == "promote@example.com"))).scalar_one()
    assert user.is_superuser and user.role == models.UserRole.ADMINISTRATOR
    assert (await login(client, "promote@example.com", "An0therPassw0rd")).status_code == 200


async def test_create_superuser_enforces_password_policy():
    import pytest

    with pytest.raises(ValueError):
        await cli.create_superuser("weak@example.com", "Weak", "short")
