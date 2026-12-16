import re
from datetime import timedelta

import pytest

from app.core.security import (
    PURPOSE_EMAIL_VERIFY,
    PURPOSE_PASSWORD_RESET,
    create_purpose_token,
)
from tests.conftest import API, PASSWORD, login, make_user, register


@pytest.fixture
def outbox(monkeypatch):
    """Capture emails instead of sending them."""
    sent = []

    async def fake_send(to, subject, body):
        sent.append({"to": to, "subject": subject, "body": body})
        return True

    monkeypatch.setattr("app.services.auth_service.send_email", fake_send)
    return sent


def token_from(email_body: str) -> str:
    return re.search(r"token=([\w\-.]+)", email_body).group(1)


# --------------------------------------------------------------------------- #
# Password reset
# --------------------------------------------------------------------------- #
async def test_forgot_password_sends_a_link_for_known_accounts(client, outbox):
    await register(client, "reset@example.com")
    outbox.clear()

    r = await client.post(f"{API}/auth/forgot-password", json={"email": "Reset@Example.com"})
    assert r.status_code == 202
    assert len(outbox) == 1
    assert outbox[0]["to"] == "reset@example.com"
    assert "/reset-password?token=" in outbox[0]["body"]


async def test_forgot_password_does_not_reveal_unknown_accounts(client, outbox):
    known = await client.post(f"{API}/auth/forgot-password", json={"email": "nobody@example.com"})
    await register(client, "real@example.com")
    outbox.clear()
    other = await client.post(f"{API}/auth/forgot-password", json={"email": "real@example.com"})

    assert known.status_code == other.status_code == 202
    assert known.json() == other.json()


async def test_unknown_address_gets_no_email(client, outbox):
    await client.post(f"{API}/auth/forgot-password", json={"email": "ghost@example.com"})
    assert outbox == []


async def test_full_reset_flow_and_link_is_single_use(client, outbox):
    await register(client, "flow@example.com")
    headers_tokens = (await login(client, "flow@example.com")).json()
    outbox.clear()

    await client.post(f"{API}/auth/forgot-password", json={"email": "flow@example.com"})
    token = token_from(outbox[0]["body"])

    r = await client.post(
        f"{API}/auth/reset-password", json={"token": token, "new_password": "BrandNewPassw0rd"}
    )
    assert r.status_code == 204

    assert (await login(client, "flow@example.com", "BrandNewPassw0rd")).status_code == 200
    assert (await login(client, "flow@example.com", PASSWORD)).status_code == 401
    # Existing sessions are signed out.
    r = await client.post(
        f"{API}/auth/refresh", json={"refresh_token": headers_tokens["refresh_token"]}
    )
    assert r.status_code == 401

    # The same link cannot be used again.
    again = await client.post(
        f"{API}/auth/reset-password", json={"token": token, "new_password": "AnotherPassw0rd1"}
    )
    assert again.status_code == 401


async def test_reset_rejects_weak_password_and_bad_tokens(client, outbox):
    await register(client, "weak@example.com")
    outbox.clear()
    await client.post(f"{API}/auth/forgot-password", json={"email": "weak@example.com"})
    token = token_from(outbox[0]["body"])

    weak = await client.post(f"{API}/auth/reset-password", json={"token": token, "new_password": "short"})
    assert weak.status_code == 422

    garbage = await client.post(
        f"{API}/auth/reset-password", json={"token": "not-a-token", "new_password": "BrandNewPassw0rd"}
    )
    assert garbage.status_code == 401


async def test_other_token_types_cannot_reset_a_password(client, user_a):
    """An access token or a verification token must not work as a reset token."""
    me = (await client.get(f"{API}/auth/me", headers=user_a.headers)).json()
    wrong_purpose = create_purpose_token(PURPOSE_EMAIL_VERIFY, me["id"], timedelta(minutes=5), email=me["email"])

    for token in (user_a.tokens["access_token"], user_a.tokens["refresh_token"], wrong_purpose):
        r = await client.post(
            f"{API}/auth/reset-password", json={"token": token, "new_password": "BrandNewPassw0rd"}
        )
        assert r.status_code == 401


async def test_expired_reset_token_is_rejected(client, user_a):
    me = (await client.get(f"{API}/auth/me", headers=user_a.headers)).json()
    expired = create_purpose_token(PURPOSE_PASSWORD_RESET, me["id"], timedelta(seconds=-5), pf="x")
    r = await client.post(
        f"{API}/auth/reset-password", json={"token": expired, "new_password": "BrandNewPassw0rd"}
    )
    assert r.status_code == 401


async def test_forged_reset_token_without_matching_fingerprint_is_rejected(client, user_a):
    me = (await client.get(f"{API}/auth/me", headers=user_a.headers)).json()
    forged = create_purpose_token(PURPOSE_PASSWORD_RESET, me["id"], timedelta(minutes=5), pf="deadbeef")
    r = await client.post(
        f"{API}/auth/reset-password", json={"token": forged, "new_password": "BrandNewPassw0rd"}
    )
    assert r.status_code == 401


# --------------------------------------------------------------------------- #
# Email verification
# --------------------------------------------------------------------------- #
async def test_registration_sends_verification_email_and_link_verifies(client, outbox):
    await register(client, "verify@example.com")
    assert len(outbox) == 1
    assert "/verify-email?token=" in outbox[0]["body"]

    token = token_from(outbox[0]["body"])
    r = await client.post(f"{API}/auth/verify-email", json={"token": token})
    assert r.status_code == 200

    headers = {"Authorization": f"Bearer {(await login(client, 'verify@example.com')).json()['access_token']}"}
    assert (await client.get(f"{API}/auth/me", headers=headers)).json()["is_verified"] is True


async def test_verification_link_dies_if_email_changes(client, outbox):
    await register(client, "old@example.com")
    token = token_from(outbox[0]["body"])

    headers = {"Authorization": f"Bearer {(await login(client, 'old@example.com')).json()['access_token']}"}
    await client.put(f"{API}/profile", headers=headers, json={"email": "new@example.com"})

    r = await client.post(f"{API}/auth/verify-email", json={"token": token})
    assert r.status_code == 401


async def test_changing_email_sends_a_new_verification_email(client, outbox):
    headers, _ = await make_user(client, "first@example.com")
    outbox.clear()
    await client.put(f"{API}/profile", headers=headers, json={"email": "second@example.com"})
    assert len(outbox) == 1
    assert outbox[0]["to"] == "second@example.com"


async def test_resend_verification(client, outbox):
    headers, _ = await make_user(client, "resend@example.com")
    outbox.clear()

    r = await client.post(f"{API}/auth/resend-verification", headers=headers)
    assert r.status_code == 202
    assert len(outbox) == 1

    await client.post(f"{API}/auth/verify-email", json={"token": token_from(outbox[0]["body"])})
    outbox.clear()
    r = await client.post(f"{API}/auth/resend-verification", headers=headers)
    assert "already verified" in r.json()["message"]
    assert outbox == []


async def test_resend_verification_requires_login(client):
    assert (await client.post(f"{API}/auth/resend-verification")).status_code == 401


async def test_email_failure_never_breaks_registration(client, monkeypatch):
    from app.core import email as email_module

    def boom(*a, **k):
        raise OSError("smtp down")

    monkeypatch.setattr(email_module.settings, "SMTP_HOST", "smtp.invalid", raising=False)
    monkeypatch.setattr(email_module, "_send_sync", boom)

    r = await register(client, "smtpdown@example.com")
    assert r.status_code == 201
