"""The create page's ideas step: five ideas for the chosen options, Refine with the doctor's
own description, and creating the project from the accepted idea. Mock providers only:
nothing is really generated."""

from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import PlanTier
from app.models.weekly_plan import WeeklyPlanDay
from app.services.content_language import in_indic_script
from app.services.providers.common import doctor_brief, generation_background
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions
from tests.api.test_generation_grounding import _Recorder, _use
from tests.api.test_studio_editor import _set_tier

_CHOICES = {"topic": "Blood pressure basics", "content_type": "Carousel", "audience": "Adults 40+", "tone": "Reassuring"}


class _IdeaRecorder(_Recorder):
    async def generate_content_ideas(self, *args, **kwargs):
        self.calls.append(("ideas", kwargs.get("language"), kwargs))
        return await super().generate_content_ideas(*args, **kwargs)


async def _doctor(client: AsyncClient, db_session: AsyncSession, email: str):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email=email)
    return body, auth_headers(body["access_token"])


@pytest.mark.asyncio
async def test_generate_ideas_returns_five_for_free(client: AsyncClient, db_session: AsyncSession):
    body, headers = await _doctor(client, db_session, "ideas@example.com")
    usage = (await client.get("/api/v1/plans/usage", headers=headers)).json()
    recorder = _IdeaRecorder()

    with _use(recorder):
        response = await client.post("/api/v1/projects/ideas", json=_CHOICES, headers=headers)

    assert response.status_code == 200, response.text
    ideas = response.json()["ideas"]
    assert len(ideas) == 5 and all(i["title"] and i["hook"] and i["plan"] for i in ideas)
    assert len({i["title"] for i in ideas}) == 5
    [(name, language, kwargs)] = recorder.calls
    assert name == "ideas" and language == "English"
    assert kwargs["count"] == 5 and kwargs["details"] == "" and kwargs["previous"] == []
    assert (await client.get("/api/v1/plans/usage", headers=headers)).json() == usage  # free, like the strategy
    # No project is made until an idea is accepted.
    assert (await client.get("/api/v1/projects", headers=headers)).json() == []


@pytest.mark.asyncio
async def test_refine_sends_the_description_and_the_ideas_already_seen(client: AsyncClient, db_session: AsyncSession):
    _, headers = await _doctor(client, db_session, "refine@example.com")
    first = (await client.post("/api/v1/projects/ideas", json=_CHOICES, headers=headers)).json()["ideas"]
    recorder = _IdeaRecorder()

    with _use(recorder):
        response = await client.post(
            "/api/v1/projects/ideas",
            json={**_CHOICES, "details": "  For newly diagnosed patients who skip their pills  ",
                  "previous": [i["title"] for i in first]},
            headers=headers,
        )

    assert response.status_code == 200, response.text
    refined = response.json()["ideas"]
    assert len(refined) == 5 and not {i["title"] for i in refined} & {i["title"] for i in first}
    assert all("newly diagnosed" in i["plan"] for i in refined)
    [(_, _, kwargs)] = recorder.calls
    assert kwargs["previous"] == [i["title"] for i in first]
    assert "skip their pills" in kwargs["details"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [{"topic": ""}, {"details": "x" * 1001}, {"previous": ["t"] * 21}, {"previous": ["x" * 201]}, {"content_type": "Poster"}],
)
async def test_ideas_validate_their_input(client: AsyncClient, db_session: AsyncSession, change: dict):
    _, headers = await _doctor(client, db_session, f"ideas422-{len(str(change))}@example.com")
    response = await client.post("/api/v1/projects/ideas", json={**_CHOICES, **change}, headers=headers)
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_ideas_check_the_plan_before_writing_anything(client: AsyncClient, db_session: AsyncSession):
    body, headers = await _doctor(client, db_session, "ideastier@example.com")
    recorder = _IdeaRecorder()
    with _use(recorder):
        hindi = await client.post("/api/v1/projects/ideas", json={**_CHOICES, "language": "Hindi"}, headers=headers)
        missing = await client.post("/api/v1/projects/ideas", json={**_CHOICES, "template_id": 999999}, headers=headers)
    assert hindi.status_code == 403 and missing.status_code == 404
    assert recorder.calls == []

    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    response = await client.post("/api/v1/projects/ideas", json={**_CHOICES, "language": "Hindi"}, headers=headers)
    assert response.status_code == 200
    assert (await client.post("/api/v1/projects/ideas", json=_CHOICES)).status_code == 401


@pytest.mark.asyncio
async def test_the_accepted_idea_becomes_the_strategy_behind_every_asset(client: AsyncClient, db_session: AsyncSession):
    _, headers = await _doctor(client, db_session, "accept@example.com")
    idea = {"title": "The salt you don't see", "hook": "Your dal might be saltier than your chips.",
            "plan": "Where hidden salt hides in home cooking, and two easy swaps."}
    recorder = _IdeaRecorder()

    with _use(recorder):
        response = await client.post(
            "/api/v1/projects", json={**_CHOICES, "name": _CHOICES["topic"], "idea": idea}, headers=headers,
        )
        assert response.status_code == 201, response.text
        project = response.json()
        approved = await client.post(f"/api/v1/projects/{project['id']}/strategy/approve", headers=headers)
        assert approved.status_code == 200

    strategy = project["strategy_text"]
    assert strategy == ('The salt you don\'t see\n\nHook: "Your dal might be saltier than your chips."\n\n'
                        "Where hidden salt hides in home cooking, and two easy swaps.")
    # No strategy is written for it: the package is the only call, and it carries the idea.
    assert [(name, background) for name, _, background in recorder.calls] == [
        ("package", generation_background(plan=strategy, doctor=doctor_brief("Cardiology"))),
    ]


@pytest.mark.asyncio
async def test_an_idea_must_be_complete(client: AsyncClient, db_session: AsyncSession):
    _, headers = await _doctor(client, db_session, "badidea@example.com")
    response = await client.post(
        "/api/v1/projects", json={**_CHOICES, "name": "x", "idea": {"title": "t", "hook": "", "plan": "p"}}, headers=headers,
    )
    assert response.status_code == 422
    # Without an idea (the mobile app) the strategy is still written for the topic.
    response = await client.post("/api/v1/projects", json={**_CHOICES, "name": "x"}, headers=headers)
    assert response.status_code == 201 and response.json()["strategy_text"]


@pytest.mark.asyncio
async def test_refine_rewrites_only_the_one_idea(client: AsyncClient, db_session: AsyncSession):
    _, headers = await _doctor(client, db_session, "refineone@example.com")
    idea = {"title": "The everyday moment", "hook": "You feel fine, so why check?", "plan": "Why checks matter without symptoms."}

    class _One(_IdeaRecorder):
        async def refine_content_idea(self, *args, **kwargs):
            self.calls.append(("refine", args, kwargs))
            return await super().refine_content_idea(*args, **kwargs)

        async def generate_content_ideas(self, *args, **kwargs):  # must not be called
            raise AssertionError("Refine must not write five new ideas")

    recorder = _One()
    with _use(recorder):
        response = await client.post(
            "/api/v1/projects/ideas/refine",
            json={**_CHOICES, "idea": idea, "details": "  For people who skip their tablets  "}, headers=headers,
        )
    assert response.status_code == 200, response.text
    refined = response.json()["idea"]
    assert refined["title"] == "Refined: The everyday moment" and "skip their tablets" in refined["plan"]
    [(name, args, kwargs)] = recorder.calls
    assert name == "refine"
    topic, label, audience, tone, sent_idea, details = args
    assert (topic, label, audience, tone) == ("Blood pressure basics", "Carousel", "Adults 40+", "Reassuring")
    assert sent_idea.title == idea["title"] and details == "For people who skip their tablets"


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [{"details": ""}, {"details": "x" * 1001}, {"idea": {"title": "t", "hook": "", "plan": "p"}}])
async def test_refine_needs_an_idea_and_a_description(client: AsyncClient, db_session: AsyncSession, change: dict):
    _, headers = await _doctor(client, db_session, f"refinebad-{len(str(change))}@example.com")
    body = {**_CHOICES, "idea": {"title": "t", "hook": "h", "plan": "p"}, "details": "more detail", **change}
    response = await client.post("/api/v1/projects/ideas/refine", json=body, headers=headers)
    assert response.status_code == 422


class _TopicRecorder(_Recorder):
    async def generate_weekly_plan(self, articles, specialization, day_count=7, language="English"):
        self.calls.append(("plan", language, ""))
        return await super().generate_weekly_plan(articles, specialization, day_count, language)

    async def generate_ideas(self, specialization, count, language="English"):
        self.calls.append(("day", language, ""))
        return await super().generate_ideas(specialization, count, language)


@pytest.mark.asyncio
async def test_the_picked_language_is_remembered_but_the_weekly_plan_stays_english(
    client: AsyncClient, db_session: AsyncSession
):
    body, headers = await _doctor(client, db_session, "ideaslang@example.com")
    assert (await client.get("/api/v1/settings", headers=headers)).json()["default_language"] == "English"
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)

    recorder = _IdeaRecorder()
    with _use(recorder):
        response = await client.post("/api/v1/projects/ideas", json={**_CHOICES, "language": "Marathi"}, headers=headers)
    assert response.status_code == 200, response.text
    # The project's ideas are in the picked language, and the next create page starts on it...
    assert [(name, language) for name, language, _ in recorder.calls] == [("ideas", "Marathi")]
    assert (await client.get("/api/v1/settings", headers=headers)).json()["default_language"] == "Marathi"

    # ...but the weekly plan's ideas are always in English.
    recorder = _TopicRecorder()
    with patch("app.api.v1.endpoints.weekly_plan.get_content_generation_provider", return_value=recorder):
        plan = (await client.get("/api/v1/weekly-plan", headers=headers)).json()
        regenerated = await client.post(f"/api/v1/weekly-plan/days/{plan['days'][0]['id']}/regenerate", headers=headers)
    assert regenerated.status_code == 200, regenerated.text
    assert [(name, language) for name, language, _ in recorder.calls] == [("plan", "English"), ("day", "English")]


@pytest.mark.asyncio
async def test_a_plan_built_in_marathi_earlier_is_rebuilt_in_english(client: AsyncClient, db_session: AsyncSession):
    _, headers = await _doctor(client, db_session, "ideaslangold@example.com")
    plan = (await client.get("/api/v1/weekly-plan", headers=headers)).json()
    # As plans were built when they followed the doctor's language: two days in Marathi,
    # one of which a project was already started from.
    marathi, started = plan["days"][0]["id"], plan["days"][1]["id"]
    project = (await client.post("/api/v1/projects", json={"name": "BP", "topic": "BP", "content_type": "Carousel"}, headers=headers))
    assert project.status_code in (200, 201), project.text
    await db_session.execute(update(WeeklyPlanDay).where(WeeklyPlanDay.id.in_([marathi, started]))
                             .values(topic="रक्तदाब समजून घ्या", label="रक्तदाब"))
    await db_session.execute(update(WeeklyPlanDay).where(WeeklyPlanDay.id == started)
                             .values(project_id=project.json()["id"]))
    await db_session.commit()

    recorder = _TopicRecorder()
    with patch("app.api.v1.endpoints.weekly_plan.get_content_generation_provider", return_value=recorder):
        rebuilt = (await client.get("/api/v1/weekly-plan", headers=headers)).json()
        again = (await client.get("/api/v1/weekly-plan", headers=headers)).json()

    assert [(name, language) for name, language, _ in recorder.calls] == [("plan", "English")]  # rebuilt once
    assert len(rebuilt["days"]) == 7 and again == rebuilt
    by_id = {d["id"]: d for d in rebuilt["days"]}
    assert marathi not in by_id  # replaced by an English day
    assert by_id[started]["topic"] == "रक्तदाब समजून घ्या"  # its content was started: kept
    assert not any(in_indic_script(d["topic"], d["label"]) for d in rebuilt["days"] if d["id"] != started)


@pytest.mark.asyncio
async def test_the_saved_language_can_be_set_and_needs_pro_for_others(client: AsyncClient, db_session: AsyncSession):
    body, headers = await _doctor(client, db_session, "ideaslang2@example.com")
    assert (await client.patch("/api/v1/settings", json={"default_language": "Hindi"}, headers=headers)).status_code == 403
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    saved = await client.patch("/api/v1/settings", json={"default_language": "hindi"}, headers=headers)
    assert saved.status_code == 200 and saved.json()["default_language"] == "Hindi"


@pytest.mark.asyncio
async def test_the_web_app_gets_one_idea_at_a_time_with_the_earlier_ones_named(client: AsyncClient, db_session: AsyncSession):
    _, headers = await _doctor(client, db_session, "one-at-a-time@example.com")
    recorder = _IdeaRecorder()

    with _use(recorder):
        first = await client.post("/api/v1/projects/ideas", json={**_CHOICES, "count": 1}, headers=headers)
        shown = [i["title"] for i in first.json()["ideas"]]
        second = await client.post("/api/v1/projects/ideas", json={**_CHOICES, "count": 1, "previous": shown}, headers=headers)

    assert first.status_code == 200 and second.status_code == 200, second.text
    assert len(first.json()["ideas"]) == 1 and len(second.json()["ideas"]) == 1
    assert [c[2]["count"] for c in recorder.calls] == [1, 1]
    assert recorder.calls[1][2]["previous"] == shown  # the next idea knows what was already shown


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [0, 6])
async def test_idea_count_stays_between_one_and_five(client: AsyncClient, db_session: AsyncSession, count: int):
    _, headers = await _doctor(client, db_session, f"count-{count}@example.com")
    response = await client.post("/api/v1/projects/ideas", json={**_CHOICES, "count": count}, headers=headers)
    assert response.status_code == 422
