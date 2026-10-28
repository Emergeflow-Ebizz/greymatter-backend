"""Picking a trending topic plans a 7-day series on it: seven daily angles on the story, on
the next seven open days from today. Days already done (content started, or the idea
accepted) stay and are skipped; past days are never touched; the series can run into next
week, whose other days are filled when that week comes round. Mock providers only."""

from datetime import date, timedelta
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.trending import TrendingTopic
from app.models.usage import UsageQuota
from app.models.weekly_plan import WeeklyPlanDay
from app.services.providers.content_generation.mock_provider import MockContentGenerationProvider
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions

_WEDNESDAY = date(2026, 10, 7)  # day_index 2; the week starts Monday 5 October
_NEXT_MONDAY = date(2026, 10, 12)


@pytest.fixture(autouse=True)
def pinned_today():
    with patch("app.api.v1.endpoints.weekly_plan._today", return_value=_WEDNESDAY):
        yield


async def _trend(db_session: AsyncSession, doctor_id: int, topic: str = "Heart attacks in under-40s") -> int:
    trend = TrendingTopic(
        doctor_id=doctor_id, week_start=date(2026, 10, 5), specialization="Cardiology", topic=topic,
        genre="The Hindu", growth="Oct 6", description="A review of cardiac registries.",
        source_url="https://news.example.local/heart", source_name="The Hindu", published_at="2026-10-06",
    )
    db_session.add(trend)
    await db_session.commit()
    return trend.id


async def _setup(client: AsyncClient, db_session: AsyncSession, email: str, seed: bool = True) -> tuple[dict, dict, int]:
    if seed:
        await seed_plan_definitions(db_session)
    body = await register_doctor(client, email=email)
    headers = auth_headers(body["access_token"])
    plan = (await client.get("/api/v1/weekly-plan", headers=headers)).json()
    return headers, plan, body["doctor"]["id"]


def _day(plan: dict, index: int) -> dict:
    return next(d for d in plan["days"] if d["day_index"] == index)


async def _pick(client, trend_id, headers):
    return await client.post(f"/api/v1/weekly-plan/trending/{trend_id}", headers=headers)


async def _credits(db_session, doctor_id) -> int:
    await db_session.commit()
    row = (await db_session.execute(select(UsageQuota).where(UsageQuota.doctor_id == doctor_id))).scalar_one_or_none()
    return row.credits_used if row else 0


@pytest.mark.asyncio
async def test_a_trend_plans_seven_days_from_today(client: AsyncClient, db_session: AsyncSession):
    headers, plan, me = await _setup(client, db_session, "series1@example.com")
    trend_id = await _trend(db_session, me)

    response = await _pick(client, trend_id, headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["already_planned"] is False
    planned = body["planned"]
    # Seven consecutive days from today (Wednesday) to next Tuesday.
    assert [d["date"] for d in planned] == [str(_WEDNESDAY + timedelta(days=k)) for k in range(7)]
    assert planned[0]["topic"] == "Heart attacks in under-40s" and planned[0]["label"] == "The news"
    assert len({d["label"] for d in planned}) == 7  # each day a different angle
    assert body["day_id"] == planned[0]["id"]

    week = body["plan"]
    for index in (2, 3, 4, 5, 6):  # this week, Wednesday to Sunday
        day = _day(week, index)
        assert day["trend_id"] == trend_id and day["status"] == "Suggested"
        # Every day carries the story's real article, so its content explains that story.
        assert day["source_url"] == "https://news.example.local/heart" and day["source_name"] == "The Hindu"
    for index in (0, 1):  # Monday and Tuesday are past: left as they were
        assert _day(week, index)["topic"] == _day(plan, index)["topic"] and _day(week, index)["trend_id"] is None

    # It runs into next week: Monday and Tuesday there.
    nxt = body["next_week"]
    assert nxt["week_start"] == str(_NEXT_MONDAY) and [d["day_index"] for d in nxt["days"]] == [0, 1]
    assert (await client.get("/api/v1/weekly-plan/next", headers=headers)).json() == nxt


@pytest.mark.asyncio
async def test_days_already_done_are_kept_and_the_series_starts_after_them(client: AsyncClient, db_session: AsyncSession):
    headers, plan, me = await _setup(client, db_session, "series2@example.com")
    wednesday, friday = _day(plan, 2), _day(plan, 4)
    # Wednesday's content is made (a project); Friday's idea is accepted.
    project = await client.post(
        "/api/v1/projects",
        json={"name": "x", "topic": wednesday["topic"], "content_type": "Carousel", "weekly_plan_day_id": wednesday["id"]},
        headers=headers,
    )
    assert project.status_code == 201
    await client.post(f"/api/v1/weekly-plan/days/{friday['id']}/accept", headers=headers)
    trend_id = await _trend(db_session, me)

    body = (await _pick(client, trend_id, headers)).json()

    dates = [d["date"] for d in body["planned"]]
    # Thursday, then Saturday and Sunday (Friday is done), then next Monday to Thursday.
    assert dates == ["2026-10-08", "2026-10-10", "2026-10-11", "2026-10-12", "2026-10-13", "2026-10-14", "2026-10-15"]
    week = body["plan"]
    assert _day(week, 2)["topic"] == wednesday["topic"] and _day(week, 2)["project_id"] == project.json()["id"]
    assert _day(week, 4)["topic"] == friday["topic"] and _day(week, 4)["status"] == "Accepted"
    assert [d["day_index"] for d in body["next_week"]["days"]] == [0, 1, 2, 3]


@pytest.mark.asyncio
async def test_picking_the_same_trend_again_changes_nothing(client: AsyncClient, db_session: AsyncSession):
    headers, _, me = await _setup(client, db_session, "series3@example.com")
    trend_id = await _trend(db_session, me)
    first = (await _pick(client, trend_id, headers)).json()
    credits = await _credits(db_session, me)

    again = await _pick(client, trend_id, headers)
    assert again.status_code == 200
    body = again.json()
    assert body["already_planned"] is True and body["day_id"] == first["day_id"]
    assert [d["id"] for d in body["planned"]] == [d["id"] for d in first["planned"]]
    assert await _credits(db_session, me) == credits  # nothing new was written or charged


@pytest.mark.asyncio
async def test_a_series_costs_two_credits_and_nothing_without_them(client: AsyncClient, db_session: AsyncSession):
    headers, plan, me = await _setup(client, db_session, "series4@example.com")
    trend_id = await _trend(db_session, me)
    before = await _credits(db_session, me)
    await _pick(client, trend_id, headers)
    assert await _credits(db_session, me) == before + 2

    other = await _trend(db_session, me, topic="Another story")
    quota = (await db_session.execute(select(UsageQuota).where(UsageQuota.doctor_id == me))).scalar_one()
    quota.credits_used = 100  # the FREE plan's monthly credits
    await db_session.commit()
    week_before = (await client.get("/api/v1/weekly-plan", headers=headers)).json()
    response = await _pick(client, other, headers)
    assert response.status_code == 402
    assert (await client.get("/api/v1/weekly-plan", headers=headers)).json() == week_before


@pytest.mark.asyncio
async def test_a_failed_series_leaves_the_plan_as_it_was(client: AsyncClient, db_session: AsyncSession):
    class _Down(MockContentGenerationProvider):
        async def generate_topic_series(self, *args, **kwargs):
            raise RuntimeError("writing service down")

    headers, plan, me = await _setup(client, db_session, "series5@example.com")
    trend_id = await _trend(db_session, me)
    before = await _credits(db_session, me)
    with patch("app.api.v1.endpoints.weekly_plan.get_content_generation_provider", return_value=_Down()):
        response = await _pick(client, trend_id, headers)
    assert response.status_code == 500 and "Nothing was saved or charged" in response.json()["detail"]
    assert (await client.get("/api/v1/weekly-plan", headers=headers)).json()["days"] == plan["days"]
    assert (await client.get("/api/v1/weekly-plan/next", headers=headers)).json() is None
    assert await _credits(db_session, me) == before


@pytest.mark.asyncio
async def test_next_week_keeps_the_series_and_fills_its_other_days(client: AsyncClient, db_session: AsyncSession):
    headers, _, me = await _setup(client, db_session, "series6@example.com")
    trend_id = await _trend(db_session, me)
    body = (await _pick(client, trend_id, headers)).json()
    series_next = {d["day_index"]: d for d in body["next_week"]["days"]}

    with patch("app.api.v1.endpoints.weekly_plan._today", return_value=_NEXT_MONDAY):
        week = (await client.get("/api/v1/weekly-plan", headers=headers)).json()

    assert week["week_start"] == str(_NEXT_MONDAY) and [d["day_index"] for d in week["days"]] == list(range(7))
    for index, day in series_next.items():  # the series' days are exactly as planned
        kept = _day(week, index)
        assert kept["id"] == day["id"] and kept["topic"] == day["topic"] and kept["trend_id"] == trend_id
    assert all(_day(week, i)["trend_id"] is None and _day(week, i)["source_url"] for i in range(2, 7))  # news fills the rest


@pytest.mark.asyncio
async def test_only_the_doctors_own_trend_and_auth(client: AsyncClient, db_session: AsyncSession):
    headers, _, _ = await _setup(client, db_session, "series7@example.com")
    assert (await _pick(client, 999999, headers)).status_code == 404
    _, _, other = await _setup(client, db_session, "series7-other@example.com", seed=False)
    assert (await _pick(client, await _trend(db_session, other), headers)).status_code == 404
    shared = TrendingTopic(topic="Old shared trend", genre="Hypertension", growth="+96%")
    db_session.add(shared)
    await db_session.commit()
    assert (await _pick(client, shared.id, headers)).status_code == 404
    assert (await client.post("/api/v1/weekly-plan/trending/1")).status_code == 401
    assert (await client.get("/api/v1/weekly-plan/next")).status_code == 401


@pytest.mark.asyncio
async def test_content_made_from_a_series_day_is_grounded_in_the_story(client: AsyncClient, db_session: AsyncSession):
    headers, _, me = await _setup(client, db_session, "series8@example.com")
    trend_id = await _trend(db_session, me)
    body = (await _pick(client, trend_id, headers)).json()
    day = body["planned"][3]
    row = (await db_session.execute(select(WeeklyPlanDay).where(WeeklyPlanDay.id == day["id"]))).scalar_one()
    assert row.source_title == "Heart attacks in under-40s" and row.source_description == "A review of cardiac registries."
    project = await client.post(
        "/api/v1/projects",
        json={"name": day["topic"], "topic": day["topic"], "content_type": "Carousel", "weekly_plan_day_id": day["id"]},
        headers=headers,
    )
    assert project.status_code == 201
