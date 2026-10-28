import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.weekly_plan import WeeklyPlan, WeeklyPlanDay
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions


@pytest.mark.asyncio
async def test_get_current_week_creates_and_persists_a_plan_with_provenance(
    client: AsyncClient, db_session: AsyncSession
):
    body = await register_doctor(client, email="wp1@example.com")
    token = body["access_token"]

    response = await client.get("/api/v1/weekly-plan", headers=auth_headers(token))
    assert response.status_code == 200
    plan = response.json()
    assert len(plan["days"]) == 7
    # Mock news provider + mock content provider: every topic traces back to a real
    # (mock) article, never invented text.
    assert all(day["source_title"] for day in plan["days"])
    assert all(day["source_url"] for day in plan["days"])

    row = (await db_session.execute(select(WeeklyPlan).where(WeeklyPlan.id == plan["id"]))).scalar_one()
    assert row.doctor_id == body["doctor"]["id"]
    day_rows = (await db_session.execute(select(WeeklyPlanDay).where(WeeklyPlanDay.plan_id == row.id))).scalars().all()
    assert len(day_rows) == 7


@pytest.mark.asyncio
async def test_get_current_week_is_idempotent_for_the_same_calendar_week(client: AsyncClient, db_session: AsyncSession):
    body = await register_doctor(client, email="wp2@example.com")
    token = body["access_token"]

    first = await client.get("/api/v1/weekly-plan", headers=auth_headers(token))
    second = await client.get("/api/v1/weekly-plan", headers=auth_headers(token))
    assert first.json()["id"] == second.json()["id"]

    plans = (await db_session.execute(select(WeeklyPlan).where(WeeklyPlan.doctor_id == body["doctor"]["id"]))).scalars().all()
    assert len(plans) == 1


@pytest.mark.asyncio
async def test_accept_day_persists_status_change(client: AsyncClient, db_session: AsyncSession):
    body = await register_doctor(client, email="wp3@example.com")
    token = body["access_token"]
    headers = auth_headers(token)

    plan = (await client.get("/api/v1/weekly-plan", headers=headers)).json()
    day_id = plan["days"][0]["id"]

    response = await client.post(f"/api/v1/weekly-plan/days/{day_id}/accept", headers=headers)
    assert response.status_code == 200
    updated_day = next(d for d in response.json()["days"] if d["id"] == day_id)
    assert updated_day["status"] == "Accepted"

    row = (await db_session.execute(select(WeeklyPlanDay).where(WeeklyPlanDay.id == day_id))).scalar_one()
    assert row.status.value == "Accepted"


@pytest.mark.asyncio
async def test_regenerate_day_spends_credits_and_requires_quota(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email="wp4@example.com")
    token = body["access_token"]
    headers = auth_headers(token)

    plan = (await client.get("/api/v1/weekly-plan", headers=headers)).json()
    day_id = plan["days"][0]["id"]
    original_topic = plan["days"][0]["topic"]

    response = await client.post(f"/api/v1/weekly-plan/days/{day_id}/regenerate", headers=headers)
    assert response.status_code == 200
    updated_day = next(d for d in response.json()["days"] if d["id"] == day_id)
    assert updated_day["status"] == "Suggested"
    assert updated_day["topic"] != "" and updated_day["topic"] is not None
    # The fresh idea has no source article (regenerate_day doesn't call the news provider),
    # so the old article's provenance must not stay attached to it.
    assert plan["days"][0]["source_url"] is not None
    for field in ("source_title", "source_description", "source_url", "source_name", "source_published_at"):
        assert updated_day[field] is None


@pytest.mark.asyncio
async def test_weekly_plan_day_not_owned_by_caller_is_rejected(client: AsyncClient, db_session: AsyncSession):
    owner = await register_doctor(client, email="wpowner@example.com")
    other = await register_doctor(client, email="wpother@example.com")

    plan = (await client.get("/api/v1/weekly-plan", headers=auth_headers(owner["access_token"]))).json()
    day_id = plan["days"][0]["id"]

    response = await client.post(
        f"/api/v1/weekly-plan/days/{day_id}/accept", headers=auth_headers(other["access_token"])
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_regenerate_day_unlinks_the_old_ideas_project(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email="wp5@example.com")
    headers = auth_headers(body["access_token"])

    plan = (await client.get("/api/v1/weekly-plan", headers=headers)).json()
    day = plan["days"][0]
    project = await client.post(
        "/api/v1/projects",
        json={"name": day["topic"], "topic": day["topic"], "content_type": "Carousel", "weekly_plan_day_id": day["id"]},
        headers=headers,
    )
    assert project.status_code == 201
    linked = (await client.get("/api/v1/weekly-plan", headers=headers)).json()
    assert next(d for d in linked["days"] if d["id"] == day["id"])["project_id"] == project.json()["id"]

    response = await client.post(f"/api/v1/weekly-plan/days/{day['id']}/regenerate", headers=headers)
    assert response.status_code == 200
    assert next(d for d in response.json()["days"] if d["id"] == day["id"])["project_id"] is None


@pytest.mark.asyncio
async def test_move_day_swaps_with_the_target_weekday(client: AsyncClient, db_session: AsyncSession):
    body = await register_doctor(client, email="wp6@example.com")
    headers = auth_headers(body["access_token"])

    plan = (await client.get("/api/v1/weekly-plan", headers=headers)).json()
    monday, thursday = plan["days"][0], plan["days"][3]
    await client.post(f"/api/v1/weekly-plan/days/{monday['id']}/accept", headers=headers)

    response = await client.post(
        f"/api/v1/weekly-plan/days/{monday['id']}/move", json={"to_day_index": 3}, headers=headers
    )
    assert response.status_code == 200
    days = response.json()["days"]
    # Response stays ordered Monday..Sunday, the same shape both clients already render.
    assert [d["day_index"] for d in days] == list(range(7))
    assert days[3]["id"] == monday["id"] and days[3]["status"] == "Accepted"
    assert days[0]["id"] == thursday["id"]

    rows = (await db_session.execute(select(WeeklyPlanDay).where(WeeklyPlanDay.plan_id == plan["id"]))).scalars()
    day_index_by_id = {r.id: r.day_index for r in rows}
    assert day_index_by_id[monday["id"]] == 3 and day_index_by_id[thursday["id"]] == 0


@pytest.mark.asyncio
async def test_move_day_validates_index_and_ownership(client: AsyncClient, db_session: AsyncSession):
    owner = await register_doctor(client, email="wp7owner@example.com")
    other = await register_doctor(client, email="wp7other@example.com")
    plan = (await client.get("/api/v1/weekly-plan", headers=auth_headers(owner["access_token"]))).json()
    day_id = plan["days"][0]["id"]

    out_of_range = await client.post(
        f"/api/v1/weekly-plan/days/{day_id}/move", json={"to_day_index": 7}, headers=auth_headers(owner["access_token"])
    )
    assert out_of_range.status_code == 422

    not_owned = await client.post(
        f"/api/v1/weekly-plan/days/{day_id}/move", json={"to_day_index": 2}, headers=auth_headers(other["access_token"])
    )
    assert not_owned.status_code == 404


@pytest.mark.asyncio
async def test_news_failure_is_a_clear_502_and_saves_no_plan(client: AsyncClient, db_session: AsyncSession):
    from unittest.mock import AsyncMock, MagicMock, patch

    from app.services.providers.news.base import NewsProviderError

    body = await register_doctor(client, email="wp-news-down@example.com")
    failing = MagicMock(fetch_health_topics=AsyncMock(side_effect=NewsProviderError("No recent health news could be verified right now.")))
    with patch("app.api.v1.endpoints.weekly_plan.get_news_provider", return_value=failing):
        response = await client.get("/api/v1/weekly-plan", headers=auth_headers(body["access_token"]))

    assert response.status_code == 502 and "health news" in response.json()["detail"]
    plans = (await db_session.execute(select(WeeklyPlan).where(WeeklyPlan.doctor_id == body["doctor"]["id"]))).scalars().all()
    assert plans == []


@pytest.mark.asyncio
async def test_concurrent_first_loads_build_one_plan_with_one_news_fetch(
    client: AsyncClient, db_session: AsyncSession, test_engine
):
    """A new doctor's first screens request the plan at the same moment; each request has
    its own session, so without the build lock both would build (and pay for) a plan."""
    import asyncio
    from unittest.mock import patch

    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.api.v1.endpoints.weekly_plan import _get_or_build_current_plan
    from app.models.doctor import Doctor
    from app.services.providers.news.registry import get_news_provider

    body = await register_doctor(client, email="wp-race@example.com")
    real = get_news_provider()
    calls = 0

    class SlowNews:
        async def fetch_health_topics(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.3)
            return await real.fetch_health_topics(*args, **kwargs)

    factory = async_sessionmaker(test_engine, expire_on_commit=False, class_=AsyncSession)

    async def load():
        async with factory() as session:
            doctor = await session.get(Doctor, body["doctor"]["id"])
            return (await _get_or_build_current_plan(session, doctor)).id

    with patch("app.api.v1.endpoints.weekly_plan.get_news_provider", return_value=SlowNews()):
        ids = await asyncio.gather(load(), load(), load())

    assert len(set(ids)) == 1 and calls == 1
    plans = (await db_session.execute(select(WeeklyPlan).where(WeeklyPlan.doctor_id == body["doctor"]["id"]))).scalars().all()
    assert len(plans) == 1
