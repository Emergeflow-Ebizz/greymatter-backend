import hashlib
import re
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.doctor import DoctorSession, LoginChallenge
from app.services import two_factor
from tests.api.helpers import auth_headers, register_doctor

_PASSWORD = "Testpass123!"


class FakeEmail:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[dict] = []
        self.fail = fail

    async def send(self, to: str, subject: str, text: str, html: str | None = None, images=()) -> None:
        if self.fail:
            raise ConnectionError("smtp down")
        self.sent.append({"to": to, "subject": subject, "text": text, "html": html, "images": list(images)})

    @property
    def last_code(self) -> str:
        return re.search(r"\b(\d{6})\b", self.sent[-1]["text"]).group(1)


class Clock:
    def __init__(self) -> None:
        self.now = datetime.now(timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta) -> None:
        self.now += timedelta(**delta)


@pytest.fixture
def email():
    fake = FakeEmail()
    with patch("app.services.two_factor.get_email_provider", return_value=fake):
        yield fake


@pytest.fixture
def clock():
    fake = Clock()
    with patch("app.services.two_factor._now", fake):
        yield fake


async def _doctor_with_2fa(client: AsyncClient, email_address: str) -> dict:
    body = await register_doctor(client, email=email_address)
    toggled = await client.patch(
        "/api/v1/users/me/security", json={"two_factor_enabled": True}, headers=auth_headers(body["access_token"])
    )
    assert toggled.status_code == 200 and toggled.json()["two_factor_enabled"] is True
    return body


async def _login(client: AsyncClient, email_address: str, password: str = _PASSWORD):
    return await client.post(
        "/api/v1/auth/login", json={"email": email_address, "password": password, "device_label": "Web browser"}
    )


async def _challenge(client: AsyncClient, email_address: str) -> str:
    response = await _login(client, email_address)
    assert response.status_code == 401 and response.json()["code"] == "two_factor_required", response.text
    return response.json()["challenge_id"]


@pytest.mark.asyncio
async def test_login_is_unchanged_when_2fa_is_off(client: AsyncClient, email: FakeEmail):
    await register_doctor(client, email="off@example.com")

    response = await _login(client, "off@example.com")

    assert response.status_code == 200
    assert {"access_token", "refresh_token", "doctor"} <= set(response.json())
    assert email.sent == []


@pytest.mark.asyncio
async def test_2fa_login_emails_a_code_and_issues_no_tokens(
    client: AsyncClient, db_session: AsyncSession, email: FakeEmail
):
    await _doctor_with_2fa(client, "on@example.com")
    sessions_before = await db_session.scalar(select(func.count()).select_from(DoctorSession))

    response = await _login(client, "on@example.com")

    assert response.status_code == 401
    body = response.json()
    assert body["code"] == "two_factor_required"
    assert "access_token" not in body and "refresh_token" not in body
    assert body["email_hint"] == "o***@example.com" and body["expires_in"] == 300 and body["resend_after"] == 60
    assert "o***@example.com" in body["detail"]
    assert email.sent[-1]["to"] == "on@example.com" and email.last_code in email.sent[-1]["subject"]
    # No session (device) exists until the code verifies.
    assert await db_session.scalar(select(func.count()).select_from(DoctorSession)) == sessions_before


@pytest.mark.asyncio
async def test_wrong_password_never_sends_a_code(client: AsyncClient, email: FakeEmail):
    await _doctor_with_2fa(client, "wrongpw@example.com")
    response = await _login(client, "wrongpw@example.com", password="nope")
    assert response.status_code == 401 and response.json()["detail"] == "Invalid email or password"
    assert email.sent == []


@pytest.mark.asyncio
async def test_only_hashes_are_stored(client: AsyncClient, db_session: AsyncSession, email: FakeEmail):
    await _doctor_with_2fa(client, "hash@example.com")
    challenge_id = await _challenge(client, "hash@example.com")

    row = (await db_session.execute(select(LoginChallenge))).scalar_one()
    assert row.challenge_hash == hashlib.sha256(challenge_id.encode()).hexdigest()
    assert email.last_code not in row.code_hash and challenge_id not in row.code_hash
    assert len(row.code_hash) == 64


@pytest.mark.asyncio
async def test_correct_code_issues_tokens_once(client: AsyncClient, db_session: AsyncSession, email: FakeEmail):
    await _doctor_with_2fa(client, "verify@example.com")
    challenge_id = await _challenge(client, "verify@example.com")

    response = await client.post(
        "/api/v1/auth/login/verify", json={"challenge_id": challenge_id, "code": f" {email.last_code[:3]} {email.last_code[3:]} "}
    )
    assert response.status_code == 200, response.text
    tokens = response.json()
    assert (await client.get("/api/v1/users/me", headers=auth_headers(tokens["access_token"]))).status_code == 200
    refreshed = await client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert refreshed.status_code == 200

    session = (await db_session.execute(select(DoctorSession).order_by(DoctorSession.id.desc()))).scalars().first()
    assert session.device_label == "Web browser"  # carried over from the password step

    replay = await client.post("/api/v1/auth/login/verify", json={"challenge_id": challenge_id, "code": email.last_code})
    assert replay.status_code == 400 and replay.json()["code"] == "challenge_invalid"


@pytest.mark.asyncio
async def test_incorrect_codes_count_down_then_lock(client: AsyncClient, email: FakeEmail):
    await _doctor_with_2fa(client, "attempts@example.com")
    challenge_id = await _challenge(client, "attempts@example.com")
    wrong = "000000" if email.last_code != "000000" else "111111"

    for left in (4, 3, 2, 1):
        response = await client.post("/api/v1/auth/login/verify", json={"challenge_id": challenge_id, "code": wrong})
        assert response.status_code == 400 and response.json()["code"] == "code_incorrect"
        assert f"{left} attempt" in response.json()["detail"]
    locked = await client.post("/api/v1/auth/login/verify", json={"challenge_id": challenge_id, "code": wrong})
    assert locked.status_code == 429 and locked.json()["code"] == "too_many_attempts"

    # Even the right code is refused once locked.
    after = await client.post("/api/v1/auth/login/verify", json={"challenge_id": challenge_id, "code": email.last_code})
    assert after.status_code == 400 and after.json()["code"] == "challenge_invalid"


@pytest.mark.asyncio
async def test_malformed_code_counts_as_incorrect(client: AsyncClient, email: FakeEmail):
    await _doctor_with_2fa(client, "malformed@example.com")
    challenge_id = await _challenge(client, "malformed@example.com")
    response = await client.post("/api/v1/auth/login/verify", json={"challenge_id": challenge_id, "code": "12ab"})
    assert response.status_code == 400 and response.json()["code"] == "code_incorrect"


@pytest.mark.asyncio
async def test_code_expires_after_five_minutes(client: AsyncClient, email: FakeEmail, clock: Clock):
    await _doctor_with_2fa(client, "expiry@example.com")
    challenge_id = await _challenge(client, "expiry@example.com")
    clock.advance(minutes=5, seconds=1)

    response = await client.post("/api/v1/auth/login/verify", json={"challenge_id": challenge_id, "code": email.last_code})
    assert response.status_code == 400 and response.json()["code"] == "code_expired"


@pytest.mark.asyncio
async def test_resend_respects_cooldown_and_replaces_the_code(client: AsyncClient, email: FakeEmail, clock: Clock):
    await _doctor_with_2fa(client, "resend@example.com")
    challenge_id = await _challenge(client, "resend@example.com")
    first_code = email.last_code

    too_soon = await client.post("/api/v1/auth/login/resend", json={"challenge_id": challenge_id})
    assert too_soon.status_code == 429 and too_soon.json()["code"] == "resend_too_soon"
    assert int(too_soon.headers["Retry-After"]) > 0 and too_soon.json()["retry_after"] > 0

    clock.advance(seconds=61)
    resent = await client.post("/api/v1/auth/login/resend", json={"challenge_id": challenge_id})
    assert resent.status_code == 200 and resent.json()["email_hint"] == "r***@example.com"
    assert len(email.sent) == 2

    if email.last_code != first_code:
        old = await client.post("/api/v1/auth/login/verify", json={"challenge_id": challenge_id, "code": first_code})
        assert old.status_code == 400 and old.json()["code"] == "code_incorrect"
    ok = await client.post("/api/v1/auth/login/verify", json={"challenge_id": challenge_id, "code": email.last_code})
    assert ok.status_code == 200


@pytest.mark.asyncio
async def test_resend_renews_an_expired_code(client: AsyncClient, email: FakeEmail, clock: Clock):
    await _doctor_with_2fa(client, "renew@example.com")
    challenge_id = await _challenge(client, "renew@example.com")
    clock.advance(minutes=6)

    assert (await client.post("/api/v1/auth/login/resend", json={"challenge_id": challenge_id})).status_code == 200
    ok = await client.post("/api/v1/auth/login/verify", json={"challenge_id": challenge_id, "code": email.last_code})
    assert ok.status_code == 200


@pytest.mark.asyncio
async def test_resends_are_capped(client: AsyncClient, email: FakeEmail, clock: Clock):
    await _doctor_with_2fa(client, "cap@example.com")
    challenge_id = await _challenge(client, "cap@example.com")
    for _ in range(two_factor.MAX_SENDS - 1):
        clock.advance(seconds=61)
        assert (await client.post("/api/v1/auth/login/resend", json={"challenge_id": challenge_id})).status_code == 200
    clock.advance(seconds=61)
    capped = await client.post("/api/v1/auth/login/resend", json={"challenge_id": challenge_id})
    assert capped.status_code == 429 and capped.json()["code"] == "too_many_codes"


@pytest.mark.asyncio
async def test_sign_in_attempts_are_rate_limited(client: AsyncClient, email: FakeEmail):
    await _doctor_with_2fa(client, "ratelimit@example.com")
    for _ in range(two_factor.MAX_CHALLENGES_PER_WINDOW):
        assert (await _login(client, "ratelimit@example.com")).json()["code"] == "two_factor_required"

    limited = await _login(client, "ratelimit@example.com")
    assert limited.status_code == 429 and limited.json()["code"] == "too_many_sign_ins"
    assert "Retry-After" in limited.headers
    assert len(email.sent) == two_factor.MAX_CHALLENGES_PER_WINDOW  # no email for the refused attempt


@pytest.mark.asyncio
async def test_a_failed_email_leaves_no_challenge(client: AsyncClient, db_session: AsyncSession):
    await _doctor_with_2fa(client, "smtpdown@example.com")
    with patch("app.services.two_factor.get_email_provider", return_value=FakeEmail(fail=True)):
        response = await _login(client, "smtpdown@example.com")
    assert response.status_code == 503 and response.json()["code"] == "code_not_sent"
    assert await db_session.scalar(select(func.count()).select_from(LoginChallenge)) == 0


@pytest.mark.asyncio
async def test_unknown_challenge_is_rejected(client: AsyncClient):
    verify = await client.post("/api/v1/auth/login/verify", json={"challenge_id": "nope", "code": "123456"})
    resend = await client.post("/api/v1/auth/login/resend", json={"challenge_id": "nope"})
    assert verify.status_code == 400 and resend.status_code == 400


@pytest.mark.asyncio
async def test_turning_2fa_off_restores_plain_login(client: AsyncClient, email: FakeEmail):
    body = await _doctor_with_2fa(client, "toggle@example.com")
    await client.patch(
        "/api/v1/users/me/security", json={"two_factor_enabled": False}, headers=auth_headers(body["access_token"])
    )
    response = await _login(client, "toggle@example.com")
    assert response.status_code == 200 and "access_token" in response.json()
