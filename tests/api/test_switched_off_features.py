"""What the web app no longer offers is switched off (app/core/features.py), and the rules
the web project page, review page and Content Studio rely on hold on the server too."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, settings
from app.models.doctor import Doctor
from app.models.enums import ContentType, PlanTier
from app.models.template import Template
from app.models.usage import UsageQuota
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions, seed_template

_PASSWORD = "Testpass123!"
_CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36"
_DEFAULTS = Settings.model_fields


@pytest.fixture
def switched_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """The shipped switches, which conftest turns on for the rest of the suite."""
    for name in ("disabled_content_types", "all_content_type_enabled", "regenerate_all_enabled", "single_export_destination"):
        monkeypatch.setattr(settings, name, _DEFAULTS[name].default)


async def _doctor(client: AsyncClient, db_session: AsyncSession, email: str) -> tuple[dict, dict]:
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email=email, phone="+91 98200 00000", reception_phone="+91 22 2640 0000")
    return body, auth_headers(body["access_token"])


async def _generated(client: AsyncClient, headers: dict, **choice) -> dict:
    choice = choice or {"content_types": ["Carousel"]}
    created = await client.post("/api/v1/projects", json={"name": "Blood pressure", "topic": "Blood pressure basics", **choice}, headers=headers)
    assert created.status_code == 201, created.text
    generated = await client.post(f"/api/v1/projects/{created.json()['id']}/strategy/approve", headers=headers)
    assert generated.status_code == 200, generated.text
    return generated.json()


async def _approved(client: AsyncClient, headers: dict, **choice) -> dict:
    project = await _generated(client, headers, **choice)
    assert (await client.post(f"/api/v1/projects/{project['id']}/review", json={"reviewed": True}, headers=headers)).status_code == 200
    approved = await client.post(f"/api/v1/projects/{project['id']}/approve", headers=headers)
    assert approved.status_code == 200, approved.text
    return approved.json()


# --- Switched off -----------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("choice", [
    {"content_types": ["Video script"]},
    {"content_types": ["Carousel", "Single Post"]},
    {"content_type": "Images"},
    {"content_types": ["All"]},
])
async def test_a_new_project_cant_use_a_switched_off_type(client: AsyncClient, db_session: AsyncSession, switched_off, choice):
    _, headers = await _doctor(client, db_session, "types@example.com")

    created = await client.post("/api/v1/projects", json={"name": "Blood pressure", "topic": "Blood pressure basics", **choice}, headers=headers)
    ideas = await client.post("/api/v1/projects/ideas", json={"name": "Blood pressure", "topic": "Blood pressure basics", **choice}, headers=headers)
    draft = await client.post(
        "/api/v1/projects/drafts", json={"topic": "Blood pressure", "content_types": choice.get("content_types", [])},
        headers=headers,
    )

    assert created.status_code == 422 and "not offered right now" in created.text
    assert ideas.status_code == 422
    assert draft.status_code == (422 if choice.get("content_types") else 201)


@pytest.mark.asyncio
async def test_carousel_and_reel_together_are_still_offered(client: AsyncClient, db_session: AsyncSession, switched_off):
    _, headers = await _doctor(client, db_session, "offered@example.com")

    project = await _generated(client, headers, content_types=["Carousel", "Reel content"])

    assert {a["key"] for a in project["assets"]} == {"carousel", "reel", "caption"}


@pytest.mark.asyncio
async def test_a_project_made_before_the_switch_still_regenerates(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    _, headers = await _doctor(client, db_session, "older@example.com")
    project = await _generated(client, headers, content_types=["Video script"])  # still on (conftest)

    monkeypatch.setattr(settings, "disabled_content_types", _DEFAULTS["disabled_content_types"].default)
    regenerated = await client.post(f"/api/v1/projects/{project['id']}/assets/script/regenerate", headers=headers)

    assert regenerated.status_code == 200, regenerated.text


@pytest.mark.asyncio
async def test_the_default_format_cant_become_a_switched_off_type(client: AsyncClient, db_session: AsyncSession, switched_off):
    _, headers = await _doctor(client, db_session, "default@example.com")

    hidden = await client.patch("/api/v1/settings", json={"default_content_type": "Single Post"}, headers=headers)
    everything = await client.patch("/api/v1/settings", json={"default_content_type": "All"}, headers=headers)

    assert hidden.status_code == 400
    assert everything.status_code == 200 and everything.json()["default_content_type"] == "All"


@pytest.mark.asyncio
async def test_a_default_saved_before_the_switch_can_be_saved_again(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    _, headers = await _doctor(client, db_session, "kept@example.com")
    assert (await client.patch("/api/v1/settings", json={"default_content_type": "Images"}, headers=headers)).status_code == 200

    monkeypatch.setattr(settings, "disabled_content_types", _DEFAULTS["disabled_content_types"].default)
    resaved = await client.patch(
        "/api/v1/settings", json={"default_content_type": "Images", "default_tone": "Friendly"}, headers=headers
    )

    assert resaved.status_code == 200


@pytest.mark.asyncio
async def test_templates_of_a_switched_off_type_arent_listed_or_accepted(
    client: AsyncClient, db_session: AsyncSession, switched_off
):
    _, headers = await _doctor(client, db_session, "templates@example.com")
    carousel = await seed_template(db_session)
    post = Template(name="Quote card", category=ContentType.SINGLE_POST, required_tier=PlanTier.FREE, description="One post.")
    retired = Template(
        name="Old carousel", category=ContentType.CAROUSEL, required_tier=PlanTier.FREE, description="Retired.", active=False
    )
    db_session.add_all([post, retired])
    await db_session.commit()
    carousel_id, retired_id = carousel.id, retired.id

    listed = (await client.get("/api/v1/templates", headers=headers)).json()
    with_retired = await client.post(
        "/api/v1/projects", json={"name": "Sleep", "topic": "Sleep", "content_types": ["Carousel"], "template_id": retired_id}, headers=headers
    )

    assert [t["id"] for t in listed] == [carousel_id]
    assert with_retired.status_code == 400 and "no longer offered" in with_retired.text


@pytest.mark.asyncio
async def test_regenerate_all_is_switched_off(client: AsyncClient, db_session: AsyncSession, switched_off):
    _, headers = await _doctor(client, db_session, "regen@example.com")
    project = await _generated(client, headers)

    response = await client.post(f"/api/v1/projects/{project['id']}/regenerate", headers=headers)

    assert response.status_code == 410


# --- Export -------------------------------------------------------------------------------------


class _Recorder:
    def __init__(self) -> None:
        self.posted: list[tuple[str, dict]] = []

    async def publish_asset(self, doctor_id: int, destination: str, asset: dict) -> dict:
        self.posted.append((destination, asset))
        return {}


@pytest.mark.asyncio
async def test_export_goes_to_one_destination_with_pictures_and_caption_only(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    _, headers = await _doctor(client, db_session, "export@example.com")
    project = await _approved(client, headers, content_types=["Carousel", "Reel content"])
    recorder = _Recorder()
    monkeypatch.setattr("app.api.v1.endpoints.projects.get_social_publish_provider", lambda: recorder)
    url = f"/api/v1/projects/{project['id']}/export"

    two = await client.post(url, json={"destinations": ["instagram", "facebook"]}, headers=headers)
    unknown = await client.post(url, json={"destinations": ["twitter"]}, headers=headers)
    none = await client.post(url, json={"destinations": []}, headers=headers)
    one = await client.post(url, json={"destinations": ["instagram"]}, headers=headers)

    assert two.status_code == 400 and unknown.status_code == 422 and none.status_code == 422
    assert one.status_code == 200 and one.json()["status"] == "Exported"
    keys = {a["key"]: a["id"] for a in project["assets"]}
    assert sorted(asset["id"] for _, asset in recorder.posted) == sorted([keys["carousel"], keys["caption"]])
    caption = next(asset for _, asset in recorder.posted if asset["id"] == keys["caption"])
    assert "hashtags" not in caption["content"]


@pytest.mark.asyncio
async def test_a_reel_only_project_is_saved_to_the_device_not_posted(client: AsyncClient, db_session: AsyncSession):
    _, headers = await _doctor(client, db_session, "reel@example.com")
    project = await _approved(client, headers, content_types=["Reel content"])
    url = f"/api/v1/projects/{project['id']}/export"

    posted = await client.post(url, json={"destinations": ["instagram"]}, headers=headers)
    saved = await client.post(url, json={"destinations": ["device"]}, headers=headers)

    assert posted.status_code == 400
    assert saved.status_code == 200 and saved.json()["status"] == "Exported"


# --- Review and approval ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_approved_content_isnt_approved_or_unticked_again(client: AsyncClient, db_session: AsyncSession):
    body, headers = await _doctor(client, db_session, "twice@example.com")
    project = await _approved(client, headers)
    await db_session.commit()
    spent = (await db_session.execute(select(UsageQuota.credits_used).where(UsageQuota.doctor_id == body["doctor"]["id"]))).scalar_one()

    again = await client.post(f"/api/v1/projects/{project['id']}/approve", headers=headers)
    untick = await client.post(f"/api/v1/projects/{project['id']}/review", json={"reviewed": False}, headers=headers)

    await db_session.commit()
    after = (await db_session.execute(select(UsageQuota.credits_used).where(UsageQuota.doctor_id == body["doctor"]["id"]))).scalar_one()
    assert again.status_code == 409 and untick.status_code == 409
    assert after == spent


@pytest.mark.asyncio
async def test_content_not_yet_generated_cant_be_ticked_or_approved(client: AsyncClient, db_session: AsyncSession):
    _, headers = await _doctor(client, db_session, "early@example.com")
    created = (await client.post("/api/v1/projects", json={"name": "Sleep", "topic": "Sleep", "content_types": ["Carousel"]}, headers=headers)).json()

    ticked = await client.post(f"/api/v1/projects/{created['id']}/review", json={"reviewed": True}, headers=headers)
    approved = await client.post(f"/api/v1/projects/{created['id']}/approve", headers=headers)

    assert ticked.status_code == 409 and approved.status_code == 409


@pytest.mark.asyncio
async def test_the_projects_list_says_which_assets_are_ready(client: AsyncClient, db_session: AsyncSession):
    _, headers = await _doctor(client, db_session, "list@example.com")
    await _generated(client, headers)

    [listed] = (await client.get("/api/v1/projects", headers=headers)).json()

    assert {(a["key"], a["status"]) for a in listed["assets"]} == {("carousel", "ready"), ("caption", "ready")}


# --- Sign-in and Content Studio -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_deactivated_account_cant_sign_in(client: AsyncClient, db_session: AsyncSession):
    await _doctor(client, db_session, "inactive@example.com")
    await db_session.execute(update(Doctor).where(Doctor.email == "inactive@example.com").values(is_active=False))
    await db_session.commit()

    response = await client.post("/api/v1/auth/login", json={"email": "inactive@example.com", "password": _PASSWORD})

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_no_template_in_the_studio_clears_the_template(client: AsyncClient, db_session: AsyncSession):
    await _doctor(client, db_session, "studio@example.com")
    template = await seed_template(db_session)
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "studio@example.com", "password": _PASSWORD, "device_label": "Web browser"},
        headers={"User-Agent": _CHROME},
    )
    headers = auth_headers(login.json()["access_token"])
    project = await _generated(client, headers, content_types=["Carousel"], template_id=template.id)
    workspace = (await client.get(f"/api/v1/studio/projects/{project['id']}", headers=headers)).json()
    language = workspace["project"]["language"]
    content = workspace["content"][language]

    saved = await client.put(
        f"/api/v1/studio/projects/{project['id']}",
        json={
            "language": language, "slides": content["slides"], "caption": content["caption"], "hashtags": [],
            "design": workspace["design"], "template_id": None,
        },
        headers=headers,
    )

    assert saved.status_code == 200, saved.text
    assert saved.json()["project"]["template_id"] is None


# --- Public review page -------------------------------------------------------------------------


async def _review_link(client: AsyncClient, headers: dict, project_id: int) -> str:
    import re
    from unittest.mock import patch

    from tests.api.helpers import Outbox

    outbox = Outbox()
    with patch("app.api.v1.endpoints.approvals.get_email_provider", return_value=outbox):
        sent = await client.post("/api/v1/approvals", json={"project_ids": [project_id], "email": "dr@clinic.in"}, headers=headers)
    assert sent.status_code == 201, sent.text
    return f"/api/v1/approvals/review/{re.search(r'/review/(\S+)', outbox.sent[-1]['text']).group(1)}"


@pytest.mark.asyncio
async def test_the_public_review_page_shows_only_the_doctors_public_details(client: AsyncClient, db_session: AsyncSession):
    _, headers = await _doctor(client, db_session, "public@example.com")
    project = await _generated(client, headers)
    link = await _review_link(client, headers, project["id"])

    page = (await client.get(link)).json()

    for doctor in (page["doctor"], page["items"][0]["workspace"]["doctor"]):
        assert doctor["reception_phone"] == "+91 22 2640 0000"
        assert not {"phone", "email", "registration_number", "plan_tier"} & doctor.keys()


@pytest.mark.asyncio
async def test_asking_for_changes_needs_a_comment(client: AsyncClient, db_session: AsyncSession):
    _, headers = await _doctor(client, db_session, "changes@example.com")
    project = await _generated(client, headers)
    link = await _review_link(client, headers, project["id"])

    blank = await client.post(link, json={"decisions": [{"project_id": project["id"], "approved": False, "comment": "  "}]})
    said = await client.post(link, json={"decisions": [{"project_id": project["id"], "approved": False, "comment": "Shorter slide 2"}]})

    assert blank.status_code == 422
    assert said.status_code == 200


@pytest.mark.asyncio
async def test_sign_out_with_an_expired_access_token_still_ends_the_session(client: AsyncClient):
    from datetime import timedelta

    from app.core.security import _create_token, decode_token

    body = await register_doctor(client, email="expired-logout@example.com")
    claims = decode_token(body["access_token"])
    expired = _create_token(claims["sub"], timedelta(minutes=-5), "access", session_id=claims["sid"])

    response = await client.post(
        "/api/v1/auth/logout", json={"refresh_token": body["refresh_token"]}, headers=auth_headers(expired)
    )
    assert response.status_code == 204
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": body["refresh_token"]})).status_code == 401
    # Neither token valid is still refused.
    assert (await client.post("/api/v1/auth/logout", headers=auth_headers(expired))).status_code == 401


@pytest.mark.asyncio
async def test_too_long_text_is_a_clear_422_not_a_server_error(client: AsyncClient):
    from unittest.mock import patch

    from tests.api.helpers import Outbox

    with patch(
        "app.services.email_verification.get_email_provider", return_value=Outbox()
    ):
        signup = await client.post(
            "/api/v1/auth/register",
            json={"email": "long@example.com", "password": _PASSWORD, "name": "Dr " + "x" * 300},
        )
    assert signup.status_code == 422
    assert signup.json()["detail"][0]["loc"][-1] == "name"

    headers = auth_headers((await register_doctor(client, email="long2@example.com"))["access_token"])
    profile = await client.patch("/api/v1/users/me", json={"clinic_address": "x" * 501}, headers=headers)
    assert profile.status_code == 422
    settings_update = await client.patch("/api/v1/settings", json={"disclaimer_text": "x" * 501}, headers=headers)
    assert settings_update.status_code == 422
    # Text within the limits still saves.
    ok = await client.patch("/api/v1/users/me", json={"clinic_address": "x" * 500}, headers=headers)
    assert ok.status_code == 200, ok.text
