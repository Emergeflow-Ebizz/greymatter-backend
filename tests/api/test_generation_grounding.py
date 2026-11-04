"""What the content model is handed: the project's language on every regeneration, and as
background the doctor's practice, the strategy the doctor approved plus the weekly-plan
article behind a topic."""

from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import PlanTier
from app.services.providers.common import doctor_brief, generation_background
from app.services.providers.content_generation.mock_provider import MockContentGenerationProvider
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions
from tests.api.test_studio_editor import _set_tier


class _Recorder(MockContentGenerationProvider):
    """The mock provider, recording the language and background of each call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None, str]] = []
        self._inside_package = False  # the mock package is built from the methods below

    def _record(self, name: str, language: str | None, background: str) -> None:
        if not self._inside_package:
            self.calls.append((name, language, background))

    async def generate_strategy(self, *args, background: str = "", **kwargs):
        self._record("strategy", None, background)
        return await super().generate_strategy(*args, **kwargs)

    async def generate_content_package(self, topic, content_type, audience, tone, language, *args, background: str = "", **kwargs):
        self._record("package", language, background)
        self._inside_package = True
        try:
            return await super().generate_content_package(topic, content_type, audience, tone, language, *args, **kwargs)
        finally:
            self._inside_package = False

    async def generate_carousel_content(self, *args, language: str = "English", background: str = "", **kwargs):
        self._record("carousel", language, background)
        return await super().generate_carousel_content(*args, **kwargs)

    async def generate_video_script(self, topic, tone, language: str = "English", background: str = "", length: str = "reel", **kw):
        self._record("script", language, background)
        return await super().generate_video_script(topic, tone, length=length, **kw)

    async def generate_caption(self, topic, language, background: str = "", **kw):
        self._record("caption", language, background)
        return await super().generate_caption(topic, language, **kw)


# register_doctor's default doctor: a cardiologist with nothing else on the profile.
DOCTOR = doctor_brief("Cardiology")


def _use(recorder: _Recorder):
    return patch("app.api.v1.endpoints.projects.get_content_generation_provider", return_value=recorder)


@pytest.mark.asyncio
async def test_regenerating_a_hindi_projects_assets_asks_for_hindi(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email="grounding-hi@example.com")
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    headers = auth_headers(body["access_token"])
    recorder = _Recorder()

    with _use(recorder):
        project = await client.post(
            "/api/v1/projects",
            json={"name": "Dengue", "topic": "Dengue prevention", "content_type": "All", "language": "Hindi"},
            headers=headers,
        )
        project_id = project.json()["id"]
        assert (await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)).status_code == 200
        for key in ("carousel", "script", "reel", "caption"):
            response = await client.post(f"/api/v1/projects/{project_id}/assets/{key}/regenerate", headers=headers)
            assert response.status_code == 200, response.text

    # The model writes Hindi itself: nothing is translated.
    assert [(name, language) for name, language, _ in recorder.calls[1:]] == [
        ("package", "Hindi"), ("carousel", "Hindi"), ("script", "Hindi"), ("script", "Hindi"), ("caption", "Hindi"),
    ]
    # Not from a weekly plan: no article, only the doctor and the approved strategy behind every asset.
    strategy = project.json()["strategy_text"]
    assert recorder.calls[0][2] == generation_background(doctor=DOCTOR)
    assert all(background == generation_background(plan=strategy, doctor=DOCTOR) for *_, background in recorder.calls[1:])


@pytest.mark.asyncio
async def test_a_weekly_plan_topic_carries_its_article_into_generation(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email="grounding-news@example.com")
    headers = auth_headers(body["access_token"])
    day = (await client.get("/api/v1/weekly-plan", headers=headers)).json()["days"][0]
    recorder = _Recorder()

    with _use(recorder):
        project = await client.post(
            "/api/v1/projects",
            json={"name": day["topic"], "topic": day["topic"], "content_type": "Carousel", "weekly_plan_day_id": day["id"]},
            headers=headers,
        )
        project_id = project.json()["id"]
        await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)
        await client.post(f"/api/v1/projects/{project_id}/assets/caption/regenerate", headers=headers)

    article = f"{day['source_title']}: {day['source_description']} ({day['source_name']})"
    with_plan = generation_background(article=article, plan=project.json()["strategy_text"], doctor=DOCTOR)
    assert [(name, background) for name, _, background in recorder.calls] == [
        ("strategy", generation_background(article=article, doctor=DOCTOR)), ("package", with_plan), ("caption", with_plan),
    ]


@pytest.mark.asyncio
async def test_another_doctors_day_is_neither_linked_nor_used(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    owner = await register_doctor(client, email="grounding-owner@example.com")
    day = (await client.get("/api/v1/weekly-plan", headers=auth_headers(owner["access_token"]))).json()["days"][0]
    other = await register_doctor(client, email="grounding-other@example.com")
    recorder = _Recorder()

    with _use(recorder):
        await client.post(
            "/api/v1/projects",
            json={"name": "x", "topic": "x", "content_type": "Carousel", "weekly_plan_day_id": day["id"]},
            headers=auth_headers(other["access_token"]),
        )

    assert recorder.calls == [("strategy", None, generation_background(doctor=DOCTOR))]
    plan = (await client.get("/api/v1/weekly-plan", headers=auth_headers(owner["access_token"]))).json()
    assert next(d for d in plan["days"] if d["id"] == day["id"])["project_id"] is None
