"""Trending topics are each doctor's own: real news in their specialty, found once a week,
and never an article a colleague in the same specialty already got that week. The mock
news provider is used throughout: nothing is really searched."""

from datetime import date
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import update

from app.models.settings import DoctorSettings
from app.models.trending import TrendingTopic
from app.services.content_language import in_indic_script
from app.services.providers.common import NewsArticle
from app.services.providers.news.mock_provider import MockNewsProvider
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions

_WEDNESDAY = date(2026, 10, 7)


class _News(MockNewsProvider):
    """The mock wire, recording each fetch's specialty and exclusions."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str]]] = []

    async def fetch_health_topics(self, specialization, count=10, exclude=()):
        self.calls.append((specialization, [a.url for a in exclude]))
        return await super().fetch_health_topics(specialization, count=count, exclude=exclude)


@pytest.fixture
def news():
    recorder = _News()
    with patch("app.api.v1.endpoints.trending.get_news_provider", return_value=recorder), \
            patch("app.api.v1.endpoints.weekly_plan._today", return_value=_WEDNESDAY):
        yield recorder


async def _doctor(client: AsyncClient, email: str, specialization: str = "Cardiology") -> dict:
    body = await register_doctor(client, email=email, specialization=specialization)
    return auth_headers(body["access_token"])


async def _trends(client: AsyncClient, headers: dict) -> list[dict]:
    response = await client.get("/api/v1/trending", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_doctors_in_one_specialty_never_see_the_same_trend(client: AsyncClient, news: _News):
    lists = [await _trends(client, await _doctor(client, f"cardio{i}@example.com")) for i in range(3)]

    assert [len(topics) for topics in lists] == [5, 5, 5]
    urls = [t["source_url"] for topics in lists for t in topics]
    titles = [t["topic"] for topics in lists for t in topics]
    assert len(set(urls)) == len(urls) == 15 and len(set(titles)) == 15
    # Each fetch was told what the colleagues before it already had.
    assert [len(excluded) for _, excluded in news.calls] == [0, 5, 10]
    assert set(news.calls[2][1]) == {t["source_url"] for t in lists[0] + lists[1]}


@pytest.mark.asyncio
async def test_a_doctor_keeps_their_trends_for_the_week(client: AsyncClient, news: _News):
    headers = await _doctor(client, "keep@example.com")
    first = await _trends(client, headers)
    again = await _trends(client, headers)

    assert again == first
    assert len(news.calls) == 1  # one news fetch a week, not one per look
    trend = first[0]
    # The real article behind it, shown as the publisher and the date.
    assert trend["genre"] == trend["source_name"] == "Grey Matter Mock Wire"
    assert trend["growth"] == "Sep 20" and trend["published_at"] == "2026-09-20T08:00:00Z"
    assert trend["description"]


@pytest.mark.asyncio
async def test_a_new_week_brings_new_trends(client: AsyncClient, news: _News):
    headers = await _doctor(client, "weekly@example.com")
    await _trends(client, headers)
    with patch("app.api.v1.endpoints.weekly_plan._today", return_value=date(2026, 10, 14)):
        await _trends(client, headers)
    assert len(news.calls) == 2


@pytest.mark.asyncio
async def test_other_specialties_are_found_on_their_own(client: AsyncClient, news: _News):
    cardio = await _trends(client, await _doctor(client, "c@example.com", "Cardiology"))
    derm = await _trends(client, await _doctor(client, "d@example.com", "Dermatology"))
    # The same spelling in another case is the same specialty.
    cardio2 = await _trends(client, await _doctor(client, "c2@example.com", "cardiology"))

    assert news.calls[0] == ("Cardiology", []) and news.calls[1] == ("Dermatology", [])
    assert len(news.calls[2][1]) == 5
    assert not {t["source_url"] for t in cardio} & {t["source_url"] for t in cardio2}
    assert len(derm) == 5


@pytest.mark.asyncio
async def test_a_trend_is_only_its_doctors_to_add(client: AsyncClient, db_session, news: _News):
    await seed_plan_definitions(db_session)  # planning a series spends credits
    mine = await _doctor(client, "mine@example.com")
    theirs = await _doctor(client, "theirs@example.com")
    their_trend = (await _trends(client, theirs))[0]
    my_trend = (await _trends(client, mine))[0]

    assert (await client.post(f"/api/v1/weekly-plan/trending/{their_trend['id']}", headers=mine)).status_code == 404
    added = await client.post(f"/api/v1/weekly-plan/trending/{my_trend['id']}", headers=mine)
    assert added.status_code == 200, added.text
    # The series' first day is the story itself, carrying its article.
    first = added.json()["planned"][0]
    day = next(d for d in added.json()["plan"]["days"] if d["id"] == first["id"])
    assert day["topic"] == my_trend["topic"] and day["source_url"] == my_trend["source_url"]
    assert len(added.json()["planned"]) == 7


@pytest.mark.asyncio
async def test_trending_needs_a_signed_in_doctor(client: AsyncClient, news: _News):
    assert (await client.get("/api/v1/trending")).status_code == 401
    assert news.calls == []


@pytest.mark.asyncio
async def test_the_hottest_topic_is_flagged_and_a_planned_one_is_selected(client: AsyncClient, db_session, news: _News):
    await seed_plan_definitions(db_session)
    headers = await _doctor(client, "hot@example.com")

    topics = await _trends(client, headers)
    assert [t["rank"] for t in topics] == list(range(len(topics)))
    assert [t["hot"] for t in topics] == [True] + [False] * (len(topics) - 1)
    assert not any(t["selected"] for t in topics)

    # Planning a topic's series (it may run into next week) marks it selected; only that one.
    planned = await client.post(f"/api/v1/weekly-plan/trending/{topics[2]['id']}", headers=headers)
    assert planned.status_code == 200, planned.text
    after = await _trends(client, headers)
    assert [t["selected"] for t in after] == [t["id"] == topics[2]["id"] for t in topics]
    assert after[0]["hot"] and after[0]["id"] == topics[0]["id"]


@pytest.mark.asyncio
async def test_trends_are_english_even_for_a_doctor_writing_in_marathi(client: AsyncClient, db_session, news: _News):
    body = await register_doctor(client, email="marathi@example.com")
    headers = auth_headers(body["access_token"])
    await db_session.execute(
        update(DoctorSettings).where(DoctorSettings.doctor_id == body["doctor"]["id"]).values(default_language="Marathi")
    )
    # Found when trends could be in another language: the week's trends are found again.
    db_session.add(TrendingTopic(
        doctor_id=body["doctor"]["id"], week_start=date(2026, 10, 5), specialization="Cardiology", rank=0,
        topic="डेंग्यूचे रुग्ण वाढले", genre="Lokmat", growth="Oct 05",
    ))
    await db_session.commit()

    async def with_a_marathi_article(specialization, count=10, exclude=()):
        articles = await MockNewsProvider().fetch_health_topics(specialization, count=count, exclude=exclude)
        return [NewsArticle(title="हृदयविकाराची लक्षणे", description="", source="Lokmat", url="https://lokmat.example/a",
                            published_at="2026-10-06"), *articles]

    with patch.object(news, "fetch_health_topics", side_effect=with_a_marathi_article):
        topics = await _trends(client, headers)

    assert len(topics) == 5
    assert not any(in_indic_script(t["topic"], t["description"]) for t in topics)
    assert all(t["source_name"] != "Lokmat" for t in topics)
