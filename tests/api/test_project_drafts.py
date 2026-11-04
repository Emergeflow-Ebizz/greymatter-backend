"""The create page is saved as the doctor goes: a Draft project holding the page as they
left it, listed with the step they reached, which becomes the project once an idea is
picked."""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions

_IDEA = {"title": "Salt and BP", "hook": "Is salt really the problem?", "plan": "What salt does, and one swap."}


async def _doctor(client: AsyncClient, db_session: AsyncSession, email: str) -> dict:
    await seed_plan_definitions(db_session)
    return auth_headers((await register_doctor(client, email=email))["access_token"])


@pytest.mark.asyncio
async def test_a_draft_is_saved_listed_with_its_step_and_becomes_the_project(client: AsyncClient, db_session: AsyncSession):
    headers = await _doctor(client, db_session, "drafts@example.com")

    started = await client.post(
        "/api/v1/projects/drafts",
        json={"topic": "Salt and blood pressure", "content_types": ["Carousel", "Reel content"],
              "state": {"form": {"tone": "Calm"}}},
        headers=headers,
    )
    assert started.status_code == 201, started.text
    draft = started.json()
    assert draft["status"] == "Draft" and draft["name"] == "Salt and blood pressure" and draft["content_type"] == "All"
    assert draft["draft_state"] == {"step": "details", "form": {"tone": "Calm"}}

    saved = await client.put(
        f"/api/v1/projects/drafts/{draft['id']}",
        json={"step": "ideas", "topic": "Salt and blood pressure", "content_types": ["Carousel"],
              "state": {"form": {"tone": "Calm"}, "ideas": [_IDEA], "picked": 0}},
        headers=headers,
    )
    assert saved.status_code == 200 and saved.json()["draft_state"]["ideas"] == [_IDEA]
    [listed] = (await client.get("/api/v1/projects", headers=headers)).json()
    assert listed["id"] == draft["id"] and listed["draft_step"] == "ideas" and "draft_state" not in listed

    made = await client.post(
        "/api/v1/projects",
        json={"name": "Salt and BP", "topic": "Salt and blood pressure", "content_type": "Carousel", "idea": _IDEA,
              "draft_id": draft["id"]},
        headers=headers,
    )
    assert made.status_code == 201, made.text
    project = made.json()
    assert project["id"] == draft["id"] and project["draft_state"] is None and project["strategy_text"]
    [listed] = (await client.get("/api/v1/projects", headers=headers)).json()
    assert listed["draft_step"] is None
    # Made: it can't be saved as a draft again, or made twice.
    again = await client.put(f"/api/v1/projects/drafts/{draft['id']}", json={"topic": "x"}, headers=headers)
    assert again.status_code == 409


@pytest.mark.asyncio
async def test_a_draft_is_the_doctors_own_and_stays_small(client: AsyncClient, db_session: AsyncSession):
    mine = await _doctor(client, db_session, "draftmine@example.com")
    theirs = auth_headers((await register_doctor(client, email="drafttheirs@example.com"))["access_token"])
    draft = (await client.post("/api/v1/projects/drafts", json={}, headers=mine)).json()
    assert draft["name"] == "Untitled draft"

    assert (await client.put(f"/api/v1/projects/drafts/{draft['id']}", json={}, headers=theirs)).status_code == 404
    taken = await client.post(
        "/api/v1/projects", json={"name": "x", "topic": "x", "content_type": "Carousel", "draft_id": draft["id"]}, headers=theirs
    )
    assert taken.status_code == 404
    huge = await client.put(f"/api/v1/projects/drafts/{draft['id']}", json={"state": {"x": "a" * 70_000}}, headers=mine)
    assert huge.status_code == 422
