import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.models.doctor import Doctor, DoctorSession
from app.models.notification import NotificationSettings
from app.models.settings import DoctorSettings
from unittest.mock import patch

from tests.api.helpers import Outbox, auth_headers, register_doctor, start_registration


@pytest.mark.asyncio
async def test_register_persists_doctor_and_default_settings_rows(client: AsyncClient, db_session: AsyncSession):
    body = await register_doctor(client, email="new@example.com")
    doctor_id = body["doctor"]["id"]

    doctor = (await db_session.execute(select(Doctor).where(Doctor.id == doctor_id))).scalar_one()
    assert doctor.email == "new@example.com"

    settings_row = (
        await db_session.execute(select(DoctorSettings).where(DoctorSettings.doctor_id == doctor_id))
    ).scalar_one()
    assert settings_row.preferred_languages == ["English"]

    notif_row = (
        await db_session.execute(select(NotificationSettings).where(NotificationSettings.doctor_id == doctor_id))
    ).scalar_one()
    assert notif_row.push_enabled is True

    session_row = (
        await db_session.execute(select(DoctorSession).where(DoctorSession.doctor_id == doctor_id))
    ).scalar_one()
    assert session_row.refresh_token_jti  # tied to the issued refresh token, not blank


@pytest.mark.asyncio
async def test_register_duplicate_email_rejected(client: AsyncClient, db_session: AsyncSession):
    """Sign-up answers the same for a taken address (so it can't be used to find out who has
    an account); only the address's owner is emailed that the account already exists, and
    no second account is made."""
    await register_doctor(client, email="dupe@example.com")
    outbox = Outbox()
    await start_registration(client, outbox, email="dupe@example.com", password="Testpass123!", name="Dr Two")
    assert outbox.sent and "already" in outbox.sent[-1]["text"].lower()
    doctors = (await db_session.execute(select(Doctor).where(Doctor.email == "dupe@example.com"))).scalars().all()
    assert len(doctors) == 1


@pytest.mark.asyncio
async def test_login_rejects_wrong_password(client: AsyncClient):
    await register_doctor(client, email="login@example.com", password="Correct-pw1")
    response = await client.post(
        "/api/v1/auth/login", json={"email": "login@example.com", "password": "Wrong-pw1"}
    )
    assert response.status_code == 401
    right = await client.post("/api/v1/auth/login", json={"email": "login@example.com", "password": "Correct-pw1"})
    assert right.status_code == 200


@pytest.mark.asyncio
async def test_refresh_rotates_the_same_session_instead_of_duplicating_it(
    client: AsyncClient, db_session: AsyncSession
):
    """Regression test: /auth/refresh used to mint a brand-new DoctorSession row on every
    call (the stored jti was never embedded in the actual JWT), so a doctor's session list
    filled up with dozens of "Unknown device" rows over time. It must now rotate the same
    row's jti/last_seen_at instead."""
    body = await register_doctor(client, email="refresh@example.com")
    doctor_id = body["doctor"]["id"]
    refresh_token = body["refresh_token"]

    sessions_before = (
        await db_session.execute(select(DoctorSession).where(DoctorSession.doctor_id == doctor_id))
    ).scalars().all()
    assert len(sessions_before) == 1
    original_session_id = sessions_before[0].id

    refresh_response = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert refresh_response.status_code == 200
    new_refresh_token = refresh_response.json()["refresh_token"]
    assert new_refresh_token != refresh_token

    sessions_after = (
        await db_session.execute(select(DoctorSession).where(DoctorSession.doctor_id == doctor_id))
    ).scalars().all()
    assert len(sessions_after) == 1
    assert sessions_after[0].id == original_session_id


@pytest.mark.asyncio
async def test_revoked_session_cannot_refresh(client: AsyncClient, db_session: AsyncSession):
    body = await register_doctor(client, email="revoke@example.com")
    access_token = body["access_token"]
    refresh_token = body["refresh_token"]

    session_row = (
        await db_session.execute(select(DoctorSession).where(DoctorSession.doctor_id == body["doctor"]["id"]))
    ).scalar_one()

    revoke_response = await client.delete(
        f"/api/v1/users/me/sessions/{session_row.id}", headers=auth_headers(access_token)
    )
    assert revoke_response.status_code == 204

    refresh_response = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert refresh_response.status_code == 401


@pytest.mark.asyncio
async def test_protected_endpoint_requires_bearer_token(client: AsyncClient):
    response = await client.get("/api/v1/users/me")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_get_profile_round_trips_via_bearer_token(client: AsyncClient):
    body = await register_doctor(client, email="profile@example.com", name="Dr Profile")
    response = await client.get("/api/v1/users/me", headers=auth_headers(body["access_token"]))
    assert response.status_code == 200
    assert response.json()["name"] == "Dr Profile"


@pytest.mark.asyncio
async def test_register_persists_sub_speciality_and_device_label(client: AsyncClient, db_session: AsyncSession):
    body = await register_doctor(
        client, email="mobilereg@example.com", name="Dr Mobile",
        sub_speciality="Interventional cardiology", device_label="iPhone 15",
    )
    assert body["doctor"]["sub_speciality"] == "Interventional cardiology"

    session_row = (
        await db_session.execute(select(DoctorSession).where(DoctorSession.doctor_id == body["doctor"]["id"]))
    ).scalar_one()
    assert session_row.device_label == "iPhone 15"


@pytest.mark.asyncio
async def test_register_creates_no_account_until_the_emailed_code_verifies(client: AsyncClient, db_session: AsyncSession):
    outbox = Outbox()
    challenge = await start_registration(client, outbox, email="verify@example.com", password="Testpass123!", name="Dr V")
    assert challenge["email_hint"] == "v***@example.com" and "access_token" not in challenge
    assert outbox.sent[-1]["to"] == "verify@example.com" and outbox.last_code in outbox.sent[-1]["subject"]
    assert (await db_session.execute(select(Doctor).where(Doctor.email == "verify@example.com"))).scalar_one_or_none() is None

    wrong = "000000" if outbox.last_code != "000000" else "111111"
    bad = await client.post("/api/v1/auth/register/verify", json={"challenge_id": challenge["challenge_id"], "code": wrong})
    assert bad.status_code == 400 and bad.json()["code"] == "code_incorrect"
    assert (await db_session.execute(select(Doctor).where(Doctor.email == "verify@example.com"))).scalar_one_or_none() is None

    ok = await client.post(
        "/api/v1/auth/register/verify", json={"challenge_id": challenge["challenge_id"], "code": outbox.last_code}
    )
    assert ok.status_code == 201 and ok.json()["doctor"]["email"] == "verify@example.com"
    # The password from the form works, and the code can't be used twice.
    login = await client.post("/api/v1/auth/login", json={"email": "verify@example.com", "password": "Testpass123!"})
    assert login.status_code == 200
    again = await client.post(
        "/api/v1/auth/register/verify", json={"challenge_id": challenge["challenge_id"], "code": outbox.last_code}
    )
    assert again.status_code == 400 and again.json()["code"] == "challenge_invalid"


@pytest.mark.asyncio
async def test_register_code_that_cannot_be_sent_leaves_nothing_behind(client: AsyncClient, db_session: AsyncSession):
    from unittest.mock import AsyncMock, MagicMock, patch

    from app.models.doctor import SignupChallenge

    failing = MagicMock(send=AsyncMock(side_effect=ConnectionError("smtp down")))
    with patch("app.services.email_verification.get_email_provider", return_value=failing):
        response = await client.post(
            "/api/v1/auth/register", json={"email": "down@example.com", "password": "Testpass123!", "name": "Dr D"}
        )
    assert response.status_code == 503 and response.json()["code"] == "code_not_sent"
    assert (await db_session.execute(select(SignupChallenge))).scalars().all() == []


@pytest.mark.asyncio
async def test_register_resend_waits_for_the_cooldown(client: AsyncClient):
    outbox = Outbox()
    challenge = await start_registration(client, outbox, email="resend@example.com", password="Testpass123!", name="Dr R")
    with patch("app.services.email_verification.get_email_provider", return_value=outbox):
        response = await client.post("/api/v1/auth/register/resend", json={"challenge_id": challenge["challenge_id"]})
    assert response.status_code == 429 and response.json()["code"] == "resend_too_soon"
    assert len(outbox.sent) == 1


async def _login_as(client: AsyncClient, email: str, device_label: str) -> dict:
    response = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": "Testpass123!", "device_label": device_label}
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_revoked_session_access_token_is_rejected_immediately(client: AsyncClient, db_session: AsyncSession):
    web = await register_doctor(client, email="revokeaccess@example.com")
    phone = await _login_as(client, "revokeaccess@example.com", "Phone")
    assert (await client.get("/api/v1/users/me", headers=auth_headers(phone["access_token"]))).status_code == 200

    phone_session = (
        await db_session.execute(select(DoctorSession).where(DoctorSession.device_label == "Phone"))
    ).scalar_one()
    revoke = await client.delete(f"/api/v1/users/me/sessions/{phone_session.id}", headers=auth_headers(web["access_token"]))
    assert revoke.status_code == 204

    assert (await client.get("/api/v1/users/me", headers=auth_headers(phone["access_token"]))).status_code == 401
    # The other device's session is untouched.
    assert (await client.get("/api/v1/users/me", headers=auth_headers(web["access_token"]))).status_code == 200


@pytest.mark.asyncio
async def test_logout_revokes_only_the_callers_session(client: AsyncClient):
    web = await register_doctor(client, email="logout@example.com")
    phone = await _login_as(client, "logout@example.com", "Phone")

    response = await client.post("/api/v1/auth/logout", headers=auth_headers(phone["access_token"]))
    assert response.status_code == 204

    assert (await client.get("/api/v1/users/me", headers=auth_headers(phone["access_token"]))).status_code == 401
    refresh = await client.post("/api/v1/auth/refresh", json={"refresh_token": phone["refresh_token"]})
    assert refresh.status_code == 401
    assert (await client.get("/api/v1/users/me", headers=auth_headers(web["access_token"]))).status_code == 200


@pytest.mark.asyncio
async def test_logout_with_legacy_access_token_uses_refresh_token(client: AsyncClient):
    body = await register_doctor(client, email="legacylogout@example.com")
    # An access token with no "sid" (issued before sessions existed) is no longer accepted...
    legacy_access = create_access_token(str(body["doctor"]["id"]))
    assert (await client.get("/api/v1/users/me", headers=auth_headers(legacy_access))).status_code == 401

    # ...but signing out with the refresh token still ends the session.
    response = await client.post(
        "/api/v1/auth/logout", json={"refresh_token": body["refresh_token"]}, headers=auth_headers(body["access_token"])
    )
    assert response.status_code == 204
    refresh = await client.post("/api/v1/auth/refresh", json={"refresh_token": body["refresh_token"]})
    assert refresh.status_code == 401


@pytest.mark.asyncio
async def test_logout_requires_authentication(client: AsyncClient):
    assert (await client.post("/api/v1/auth/logout")).status_code == 401


@pytest.mark.asyncio
async def test_the_week_is_prepared_once_the_password_is_right(client: AsyncClient):
    from unittest.mock import patch

    with patch("app.api.v1.endpoints.auth.prepare_week") as prepare:
        body = await register_doctor(client, email="week-prep@example.com")
        assert [c.args for c in prepare.call_args_list] == [(body["doctor"]["id"],)]  # at sign-up

        prepare.reset_mock()
        wrong = await client.post("/api/v1/auth/login", json={"email": "week-prep@example.com", "password": "Wrong-123!"})
        assert wrong.status_code == 401 and not prepare.called

        right = await client.post("/api/v1/auth/login", json={"email": "week-prep@example.com", "password": "Testpass123!"})
        assert right.status_code in (200, 401), right.text  # signed in, or the emailed code asked for
        prepare.assert_called_once_with(body["doctor"]["id"])


@pytest.mark.asyncio
async def test_reception_contacts_are_kept_from_sign_up_and_can_be_changed(client: AsyncClient, db_session: AsyncSession):
    body = await register_doctor(
        client, email="reception@example.com", reception_phone="+91 98765 43210", reception_email="front.desk@clinic.in"
    )
    assert body["doctor"]["reception_phone"] == "+91 98765 43210"
    assert body["doctor"]["reception_email"] == "front.desk@clinic.in"
    doctor = (await db_session.execute(select(Doctor).where(Doctor.id == body["doctor"]["id"]))).scalar_one()
    assert (doctor.reception_phone, doctor.reception_email) == ("+91 98765 43210", "front.desk@clinic.in")

    headers = auth_headers(body["access_token"])
    profile = (await client.get("/api/v1/users/me", headers=headers)).json()
    assert profile["reception_email"] == "front.desk@clinic.in"
    changed = await client.patch("/api/v1/users/me", json={"reception_phone": "020 2567 8910", "reception_email": ""},
                                 headers=headers)
    assert changed.status_code == 200, changed.text
    assert changed.json()["reception_phone"] == "020 2567 8910"
    assert changed.json()["reception_email"] is None  # a cleared field on the form


@pytest.mark.asyncio
@pytest.mark.parametrize("fields", [{"reception_email": "not-an-email"}, {"reception_phone": "123"},
                                    {"reception_phone": "1" * 31}])
async def test_reception_contacts_are_checked(client: AsyncClient, fields: dict):
    response = await client.post(
        "/api/v1/auth/register", json={"email": "badreception@example.com", "password": "Testpass123!", "name": "Dr X", **fields}
    )
    assert response.status_code == 422
    body = await register_doctor(client, email="badpatch@example.com")
    patched = await client.patch("/api/v1/users/me", json=fields, headers=auth_headers(body["access_token"]))
    assert patched.status_code == 422


@pytest.mark.asyncio
async def test_an_older_sign_up_without_reception_details_still_verifies(client: AsyncClient):
    body = await register_doctor(client, email="noreception@example.com")
    assert body["doctor"]["reception_phone"] is None and body["doctor"]["reception_email"] is None
