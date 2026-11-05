import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.doctor import Doctor
from app.models.enums import PlanTier
from app.models.settings import DoctorSettings
from app.models.weekly_plan import WeeklyPlanDay
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions


async def _doctor(client: AsyncClient, email: str) -> tuple[dict, dict]:
    body = await register_doctor(client, email=email)
    return body, auth_headers(body["access_token"])


async def _set_tier(db_session: AsyncSession, doctor_id: int, tier: PlanTier) -> None:
    await db_session.execute(update(Doctor).where(Doctor.id == doctor_id).values(plan_tier=tier))
    await db_session.commit()


@pytest.mark.asyncio
async def test_settings_round_trip_every_group(client: AsyncClient):
    _, headers = await _doctor(client, "prefs@example.com")
    patch = {
        "default_content_type": "Video script",
        "default_tone": "Myth-busting",
        "always_append_citations": False,
        "disclaimer_text": "For education only. Consult your doctor.",
        "brand_preferences": {"palette": "Monochrome", "typeface": "Georgia + Manrope", "watermark_position": "tl"},
        "app_preferences": {"theme": "dark", "large_text": True, "autoplay_video": "never", "offline_drafts": False},
    }
    saved = await client.patch("/api/v1/settings", json=patch, headers=headers)
    assert saved.status_code == 200, saved.text
    reloaded = (await client.get("/api/v1/settings", headers=headers)).json()
    for key, value in patch.items():
        assert reloaded[key] == value


@pytest.mark.asyncio
async def test_free_plan_cannot_turn_on_hindi_or_marathi(client: AsyncClient):
    _, headers = await _doctor(client, "freelang@example.com")
    response = await client.patch("/api/v1/settings", json={"preferred_languages": ["English", "Hindi"]}, headers=headers)
    assert response.status_code == 403
    assert isinstance(response.json()["detail"], str) and response.json()["required_tier"] == "PRO"
    assert (await client.get("/api/v1/settings", headers=headers)).json()["preferred_languages"] == ["English"]


@pytest.mark.asyncio
async def test_pro_plan_languages_are_normalized(client: AsyncClient, db_session: AsyncSession):
    body, headers = await _doctor(client, "prolang@example.com")
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)

    response = await client.patch("/api/v1/settings", json={"preferred_languages": ["marathi", "Hindi", "Hindi"]}, headers=headers)
    assert response.status_code == 200
    assert response.json()["preferred_languages"] == ["English", "Marathi", "Hindi"]

    unknown = await client.patch("/api/v1/settings", json={"preferred_languages": ["Klingon"]}, headers=headers)
    assert unknown.status_code == 400 and "Klingon" in unknown.json()["detail"]


@pytest.mark.asyncio
async def test_default_format_accepts_any_casing_but_not_unknown_values(client: AsyncClient):
    _, headers = await _doctor(client, "format@example.com")
    # The mobile app edits this as free text.
    ok = await client.patch("/api/v1/settings", json={"default_content_type": " single post "}, headers=headers)
    assert ok.status_code == 200 and ok.json()["default_content_type"] == "Single Post"
    bad = await client.patch("/api/v1/settings", json={"default_content_type": "Podcast"}, headers=headers)
    assert bad.status_code == 400 and isinstance(bad.json()["detail"], str) and "Carousel" in bad.json()["detail"]


@pytest.mark.asyncio
async def test_downgraded_doctor_can_still_save_other_settings(client: AsyncClient, db_session: AsyncSession):
    body, headers = await _doctor(client, "downgrade@example.com")
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    await client.patch("/api/v1/settings", json={"preferred_languages": ["English", "Hindi"]}, headers=headers)
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.FREE)

    assert (await client.patch("/api/v1/settings", json={"default_tone": "Awareness"}, headers=headers)).status_code == 200
    turned_off = await client.patch("/api/v1/settings", json={"preferred_languages": ["English"]}, headers=headers)
    assert turned_off.status_code == 200 and turned_off.json()["preferred_languages"] == ["English"]


async def _caption_after_generation(client: AsyncClient, headers: dict, weekly_plan_day_id: int | None = None) -> str:
    created = await client.post(
        "/api/v1/projects",
        json={"name": "x", "topic": "BP basics", "content_type": "Carousel", "weekly_plan_day_id": weekly_plan_day_id},
        headers=headers,
    )
    project_id = created.json()["id"]
    approved = await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)
    assert approved.status_code == 200, approved.text
    return next(a for a in approved.json()["assets"] if a["key"] == "caption")["content"]["caption"]


@pytest.mark.asyncio
async def test_disclaimer_is_appended_to_generated_captions(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    _, headers = await _doctor(client, "disclaimer@example.com")
    await client.patch("/api/v1/settings", json={"disclaimer_text": "Educational only. Not medical advice."}, headers=headers)

    caption = await _caption_after_generation(client, headers)
    assert caption.endswith("\n\nEducational only. Not medical advice.")


@pytest.mark.asyncio
async def test_generated_captions_leave_the_source_line_to_the_studio(client: AsyncClient, db_session: AsyncSession):
    # The news source is off by default: the studio's "Include sources" switch adds it.
    await seed_plan_definitions(db_session)
    _, headers = await _doctor(client, "citation@example.com")
    plan = (await client.get("/api/v1/weekly-plan", headers=headers)).json()
    caption = await _caption_after_generation(client, headers, weekly_plan_day_id=plan["days"][0]["id"])
    assert "Source:" not in caption


@pytest.mark.asyncio
async def test_the_old_stock_disclaimer_is_not_added(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    _, headers = await _doctor(client, "stockdisclaimer@example.com")
    await client.patch("/api/v1/settings", json={"disclaimer_text": "Educational only"}, headers=headers)
    caption = await _caption_after_generation(client, headers)
    assert "Educational only" not in caption


@pytest.mark.asyncio
async def test_no_source_means_no_citation_line(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    _, headers = await _doctor(client, "nosource@example.com")
    caption = await _caption_after_generation(client, headers)  # not from a plan day
    assert "Source:" not in caption


@pytest.mark.asyncio
async def test_regenerated_caption_keeps_the_footer(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    _, headers = await _doctor(client, "regenfooter@example.com")
    await client.patch("/api/v1/settings", json={"disclaimer_text": "Consult your doctor."}, headers=headers)
    created = await client.post(
        "/api/v1/projects", json={"name": "x", "topic": "BP", "content_type": "Carousel"}, headers=headers
    )
    project_id = created.json()["id"]
    await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)

    regenerated = await client.post(f"/api/v1/projects/{project_id}/assets/caption/regenerate", headers=headers)
    caption = next(a for a in regenerated.json()["assets"] if a["key"] == "caption")["content"]["caption"]
    assert caption.endswith("\n\nConsult your doctor.") and caption.count("Consult your doctor.") == 1


@pytest.mark.asyncio
async def test_blank_disclaimer_adds_nothing(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    body, headers = await _doctor(client, "blank@example.com")
    await client.patch("/api/v1/settings", json={"disclaimer_text": "   ", "always_append_citations": False}, headers=headers)
    caption = await _caption_after_generation(client, headers)
    assert not caption.endswith("\n\n")
    prefs = (await db_session.execute(select(DoctorSettings).where(DoctorSettings.doctor_id == body["doctor"]["id"]))).scalar_one()
    assert prefs.disclaimer_text.strip() == ""


@pytest.mark.asyncio
async def test_citation_is_dropped_once_the_day_holds_another_idea(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    _, headers = await _doctor(client, "stale@example.com")
    day = (await client.get("/api/v1/weekly-plan", headers=headers)).json()["days"][0]
    created = await client.post(
        "/api/v1/projects",
        json={"name": "x", "topic": day["topic"], "content_type": "Carousel", "weekly_plan_day_id": day["id"]},
        headers=headers,
    )
    # The day is regenerated after the project was created - its project link is cleared.
    await db_session.execute(update(WeeklyPlanDay).where(WeeklyPlanDay.id == day["id"]).values(project_id=None))
    await db_session.commit()

    approved = await client.post(f"/api/v1/projects/{created.json()['id']}/strategy/approve", headers=headers)
    caption = next(a for a in approved.json()["assets"] if a["key"] == "caption")["content"]["caption"]
    assert "Source:" not in caption
