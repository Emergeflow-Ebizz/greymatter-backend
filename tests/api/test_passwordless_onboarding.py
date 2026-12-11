"""The sign-up flow without a password: the account signs in with emailed codes, is created
once the code verifies, and is finished (clinic, consent) on the last step."""

import re
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.doctor import Doctor, LoginChallenge
from tests.api.helpers import Outbox, auth_headers, register_doctor, start_registration


async def _sign_up_without_password(client: AsyncClient, email: str = "nopass@example.com") -> dict:
    outbox = Outbox()
    challenge = await start_registration(
        client, outbox, email=email, name="Dr. Ananya Mehta", specialization="Cardiology", phone="+91 98200 12345"
    )
    response = await client.post(
        "/api/v1/auth/register/verify", json={"challenge_id": challenge["challenge_id"], "code": outbox.last_code}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _ask_for_code(client: AsyncClient, email: str, outbox: Outbox):
    with patch("app.services.two_factor.get_email_provider", return_value=outbox):
        return await client.post("/api/v1/auth/login/code", json={"email": email, "device_label": "Web browser"})


@pytest.mark.asyncio
async def test_sign_up_without_a_password_creates_an_unfinished_account(client: AsyncClient, db_session: AsyncSession):
    body = await _sign_up_without_password(client)
    assert body["doctor"]["onboarding_completed_at"] is None
    assert body["doctor"]["privacy_consent_at"] is None
    assert body["doctor"]["phone"] == "+91 98200 12345"
    doctor = (await db_session.execute(select(Doctor).where(Doctor.email == "nopass@example.com"))).scalar_one()
    assert doctor.hashed_password  # an unknown random password, never empty


@pytest.mark.asyncio
async def test_sign_up_with_a_password_is_finished_straight_away(client: AsyncClient):
    body = await register_doctor(client, email="withpass@example.com")
    assert body["doctor"]["onboarding_completed_at"] is not None


@pytest.mark.asyncio
async def test_last_step_needs_consent_and_marks_the_account_finished(client: AsyncClient):
    token = (await _sign_up_without_password(client))["access_token"]
    refused = await client.post("/api/v1/users/me/onboarding", json={"privacy_consent": False}, headers=auth_headers(token))
    assert refused.status_code == 422

    done = await client.post("/api/v1/users/me/onboarding", json={"privacy_consent": True}, headers=auth_headers(token))
    assert done.status_code == 200
    first = done.json()
    assert first["onboarding_completed_at"] and first["privacy_consent_at"]

    again = await client.post("/api/v1/users/me/onboarding", json={"privacy_consent": True}, headers=auth_headers(token))
    assert again.json()["privacy_consent_at"] == first["privacy_consent_at"]


@pytest.mark.asyncio
async def test_email_code_sign_in(client: AsyncClient):
    await _sign_up_without_password(client, "codein@example.com")
    outbox = Outbox()
    response = await _ask_for_code(client, "CodeIn@example.com", outbox)
    assert response.status_code == 202
    challenge = response.json()
    assert challenge["email_hint"] == "c***@example.com" and "access_token" not in challenge
    assert outbox.sent[-1]["to"] == "codein@example.com"
    assert "change your password" not in outbox.sent[-1]["text"]

    wrong = "000000" if outbox.last_code != "000000" else "111111"
    bad = await client.post("/api/v1/auth/login/verify", json={"challenge_id": challenge["challenge_id"], "code": wrong})
    assert bad.status_code == 400 and bad.json()["code"] == "code_incorrect"

    ok = await client.post(
        "/api/v1/auth/login/verify", json={"challenge_id": challenge["challenge_id"], "code": outbox.last_code}
    )
    assert ok.status_code == 200 and ok.json()["doctor"]["email"] == "codein@example.com"


@pytest.mark.asyncio
async def test_email_code_sign_in_works_for_password_accounts_too(client: AsyncClient):
    await register_doctor(client, email="haspass@example.com")
    outbox = Outbox()
    challenge = (await _ask_for_code(client, "haspass@example.com", outbox)).json()
    ok = await client.post(
        "/api/v1/auth/login/verify", json={"challenge_id": challenge["challenge_id"], "code": outbox.last_code}
    )
    assert ok.status_code == 200


@pytest.mark.asyncio
async def test_unknown_email_gets_the_same_answer_and_a_sign_up_note(client: AsyncClient, db_session: AsyncSession):
    outbox = Outbox()
    response = await _ask_for_code(client, "nobody@example.com", outbox)
    assert response.status_code == 202
    challenge = response.json()
    assert set(challenge) == {"challenge_id", "email_hint", "expires_in", "resend_after"}
    assert challenge["email_hint"] == "n***@example.com"
    # No code is sent: the owner is told there's no account and where to sign up.
    assert len(outbox.sent) == 1 and "/register" in outbox.sent[0]["text"]
    assert not re.search(r"\d{6}", outbox.sent[0]["text"])

    # Guesses read like a real challenge's and lock it the same way.
    first = await client.post("/api/v1/auth/login/verify", json={"challenge_id": challenge["challenge_id"], "code": "123456"})
    assert first.status_code == 400 and first.json()["detail"] == "That code isn't right. 4 attempts left."
    resend = await client.post("/api/v1/auth/login/resend", json={"challenge_id": challenge["challenge_id"]})
    assert resend.status_code == 429 and resend.json()["code"] == "resend_too_soon"

    decoy = (await db_session.execute(select(LoginChallenge).where(LoginChallenge.email == "nobody@example.com"))).scalar_one()
    assert decoy.doctor_id is None


@pytest.mark.asyncio
async def test_clinic_search_is_off_without_a_key(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(settings, "google_places_api_key", None)
    token = (await _sign_up_without_password(client))["access_token"]
    response = await client.get("/api/v1/places/search", params={"q": "Mumbai Heart"}, headers=auth_headers(token))
    assert response.status_code == 200 and response.json() == {"available": False, "results": []}


@pytest.mark.asyncio
async def test_clinic_search_returns_google_matches(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(settings, "google_places_api_key", "test-key")
    token = (await _sign_up_without_password(client))["access_token"]
    google = MagicMock()
    google.raise_for_status = MagicMock()
    google.json = MagicMock(return_value={"places": [{
        "id": "abc",
        "displayName": {"text": "Mumbai Heart Clinic"},
        "formattedAddress": "Shop 4, Hill Road, Bandra West, Mumbai 400050",
        "internationalPhoneNumber": "+91 22 2640 0000",
    }]})
    post = AsyncMock(return_value=google)
    with patch.object(httpx.AsyncClient, "post", post):
        response = await client.get("/api/v1/places/search", params={"q": "Mumbai Heart"}, headers=auth_headers(token))
    assert response.status_code == 200
    assert response.json() == {"available": True, "results": [{
        "id": "abc", "name": "Mumbai Heart Clinic", "address": "Shop 4, Hill Road, Bandra West, Mumbai 400050",
        "phone": "22 2640 0000",
    }]}
    sent = post.await_args.kwargs
    assert sent["headers"]["X-Goog-Api-Key"] == "test-key" and sent["json"]["regionCode"] == "IN"


@pytest.mark.asyncio
async def test_clinic_search_needs_sign_in(client: AsyncClient):
    response = await client.get("/api/v1/places/search", params={"q": "Mumbai Heart"})
    assert response.status_code == 401
