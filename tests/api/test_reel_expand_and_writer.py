"""The reel's "Expand on this idea", the writer's busy and retry handling, and weekly topics
that stay specific to the doctor's field. Mock providers; nothing is really generated."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import anthropic
import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.providers.common import script_seconds, spoken_words
from app.services.providers.content_generation.anthropic_provider import AnthropicContentProvider
from app.services.providers.content_generation.mock_provider import MockContentGenerationProvider
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions


async def _reel_project(client: AsyncClient, db_session: AsyncSession, email: str) -> tuple[dict, dict]:
    await seed_plan_definitions(db_session)
    headers = auth_headers((await register_doctor(client, email=email))["access_token"])
    created = await client.post(
        "/api/v1/projects", json={"name": "Panic", "topic": "Panic attacks", "content_types": ["Reel content"]}, headers=headers
    )
    assert created.status_code == 201, created.text
    project = await client.post(f"/api/v1/projects/{created.json()['id']}/strategy/approve", headers=headers)
    assert project.status_code == 200, project.text
    return headers, project.json()


def _reel(project: dict) -> list[dict]:
    return next(a for a in project["assets"] if a["key"] == "reel")["content"]["beats"]


async def _credits_used(client: AsyncClient, headers: dict) -> int:
    return (await client.get("/api/v1/plans/usage", headers=headers)).json()["credits_used"]


@pytest.mark.asyncio
async def test_expand_keeps_every_line_adds_more_and_reopens_review(client: AsyncClient, db_session: AsyncSession):
    headers, project = await _reel_project(client, db_session, "expand@example.com")
    before = _reel(project)
    assert (await client.post(f"/api/v1/projects/{project['id']}/review", json={"reviewed": True}, headers=headers)).status_code == 200
    assert (await client.post(f"/api/v1/projects/{project['id']}/approve", headers=headers)).status_code == 200
    used = await _credits_used(client, headers)

    response = await client.post(f"/api/v1/projects/{project['id']}/assets/reel/expand", headers=headers)

    assert response.status_code == 200, response.text
    after = _reel(response.json())
    assert [b["label"] for b in after] == [b["label"] for b in before]
    assert all(new["text"].startswith(old["text"]) for old, new in zip(before, after, strict=True))
    assert spoken_words(after) > spoken_words(before)
    assert 60 <= script_seconds(after) <= 90
    assert response.json()["status"] == "In Review" and response.json()["reviewed"] is False
    assert await _credits_used(client, headers) == used + 2


@pytest.mark.asyncio
async def test_expand_stops_at_the_longest_a_reel_runs(client: AsyncClient, db_session: AsyncSession):
    headers, project = await _reel_project(client, db_session, "expandcap@example.com")

    class Wordy(MockContentGenerationProvider):
        async def expand_script(self, topic, beats, *args, **kwargs):
            return [{**b, "text": b["text"] + " more" * 60} for b in beats]

    url = f"/api/v1/projects/{project['id']}/assets/reel/expand"
    with patch("app.api.v1.endpoints.projects.get_content_generation_provider", return_value=Wordy()):
        grown = await client.post(url, headers=headers)
    assert grown.status_code == 200, grown.text
    assert script_seconds(_reel(grown.json())) == 90

    used = await _credits_used(client, headers)
    again = await client.post(url, headers=headers)
    assert again.status_code == 409
    assert "as long as it can" in again.json()["detail"]
    assert await _credits_used(client, headers) == used


@pytest.mark.asyncio
async def test_only_scripts_expand(client: AsyncClient, db_session: AsyncSession):
    headers, project = await _reel_project(client, db_session, "expandcaption@example.com")
    response = await client.post(f"/api/v1/projects/{project['id']}/assets/caption/expand", headers=headers)
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_an_overloaded_writer_reads_as_busy(client: AsyncClient, db_session: AsyncSession):
    headers, project = await _reel_project(client, db_session, "overloaded@example.com")

    class Overloaded(MockContentGenerationProvider):
        async def expand_script(self, *args, **kwargs):
            request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
            raise anthropic.OverloadedError("Overloaded", response=httpx.Response(529, request=request), body=None)

    with patch("app.api.v1.endpoints.projects.get_content_generation_provider", return_value=Overloaded()):
        response = await client.post(f"/api/v1/projects/{project['id']}/assets/reel/expand", headers=headers)
    assert response.status_code == 502
    assert response.json()["detail"].startswith("The writing service is busy right now")


def _message(*blocks, stop_reason="end_turn"):
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason)


@pytest.mark.asyncio
async def test_a_text_answer_instead_of_the_tool_is_asked_once_more():
    text = SimpleNamespace(type="text", text="Here are some ideas...")
    tool = SimpleNamespace(type="tool_use", name="submit_ideas", input={"ideas": [{"topic": "Panic attacks", "label": "Explainer"}]})
    client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(side_effect=[_message(text), _message(tool)])))

    ideas = await AnthropicContentProvider(api_key="test", client=client).generate_ideas("Psychiatry", 1)

    assert ideas == [{"topic": "Panic attacks", "label": "Explainer"}]
    assert client.messages.create.await_count == 2
    # Weekly topics are asked to stay specific and inside the doctor's field.
    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert "Every topic must sit inside Psychiatry" in prompt and "umbrella title" in prompt
