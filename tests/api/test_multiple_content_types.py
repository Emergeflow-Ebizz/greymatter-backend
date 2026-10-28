"""Several content types in one project: each chosen type's assets are made (one shared
caption), in one generation. Mock providers only: nothing is really generated."""

from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.providers.content_generation.mock_provider import MockContentGenerationProvider
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions
from tests.api.test_carousel_templates import _designed


class _Recorder(MockContentGenerationProvider):
    def __init__(self):
        self.packages: list[tuple[str, set]] = []
        self.ideas: list[str] = []

    async def generate_content_package(self, topic, content_type, *args, parts=(), **kwargs):
        self.packages.append((content_type, set(parts)))
        return await super().generate_content_package(topic, content_type, *args, parts=parts, **kwargs)

    async def generate_content_ideas(self, topic, content_type, *args, **kwargs):
        self.ideas.append(content_type)
        return await super().generate_content_ideas(topic, content_type, *args, **kwargs)


async def _doctor(client, db_session, email):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email=email)
    return auth_headers(body["access_token"])


async def _make(client, headers, **choice):
    response = await client.post("/api/v1/projects", json={"name": "BP", "topic": "Blood pressure basics", **choice}, headers=headers)
    return response


@pytest.mark.asyncio
@pytest.mark.parametrize("types, assets, label", [
    (["Carousel", "Reel content"], ["carousel", "reel", "caption"], "Carousel and Reel content"),
    (["Video script", "Single Post"], ["script", "caption", "post"], "Video script and Single Post"),
    (["Reel content", "Video script", "Images"], ["reel", "script", "caption", "images"], "Reel content, Video script and Images"),
])
async def test_each_chosen_type_is_made_with_one_caption(client: AsyncClient, db_session: AsyncSession, types, assets, label):
    headers = await _doctor(client, db_session, f"multi-{len(label)}@example.com")
    recorder = _Recorder()
    with patch("app.api.v1.endpoints.projects.get_content_generation_provider", return_value=recorder):
        created = await _make(client, headers, content_types=types)
        assert created.status_code == 201, created.text
        project = created.json()
        assert project["content_types"] == types and project["content_type"] == "All"
        approved = await client.post(f"/api/v1/projects/{project['id']}/strategy/approve", headers=headers)

    assert approved.status_code == 200, approved.text
    assert [a["key"] for a in approved.json()["assets"]] == assets
    assert all(a["status"] == "ready" for a in approved.json()["assets"])
    # One content-model call for all of them, told exactly what to make.
    assert recorder.packages == [(label, set(assets))]
    listed = (await client.get("/api/v1/projects", headers=headers)).json()
    assert listed[0]["content_types"] == types


@pytest.mark.asyncio
async def test_one_type_or_all_work_as_before(client: AsyncClient, db_session: AsyncSession):
    headers = await _doctor(client, db_session, "single@example.com")
    one = (await _make(client, headers, content_types=["Reel content"])).json()
    assert one["content_type"] == "Reel content" and one["content_types"] == ["Reel content"]
    old_style = (await _make(client, headers, content_type="Video script")).json()  # as the mobile app sends it
    assert old_style["content_types"] == ["Video script"]
    everything = (await _make(client, headers, content_types=["All", "Reel content"])).json()
    assert everything["content_type"] == "All" and everything["content_types"] == ["All"]
    approved = (await client.post(f"/api/v1/projects/{everything['id']}/strategy/approve", headers=headers)).json()
    assert [a["key"] for a in approved["assets"]] == ["carousel", "reel", "script", "caption", "post"]

    assert (await _make(client, headers)).status_code == 422
    assert (await _make(client, headers, content_types=[])).status_code == 422
    assert (await _make(client, headers, content_types=["Poster"])).status_code == 422


@pytest.mark.asyncio
async def test_a_carousel_template_needs_a_carousel_among_the_types(client: AsyncClient, db_session: AsyncSession):
    headers = await _doctor(client, db_session, "multitpl@example.com")
    vitals = await _designed(db_session, "vitals")
    without = await _make(client, headers, content_types=["Reel content", "Video script"], template_id=vitals)
    assert without.status_code == 400 and "include Carousel" in without.json()["detail"]
    with_carousel = await _make(client, headers, content_types=["Carousel", "Reel content"], template_id=vitals)
    assert with_carousel.status_code == 201
    approved = (await client.post(f"/api/v1/projects/{with_carousel.json()['id']}/strategy/approve", headers=headers)).json()
    carousel = next(a for a in approved["assets"] if a["key"] == "carousel")
    assert all("template" in s for s in carousel["content"]["slides"])  # drawn in the template
    assert {a["key"] for a in approved["assets"]} == {"carousel", "reel", "caption"}


@pytest.mark.asyncio
async def test_ideas_are_written_for_every_chosen_type(client: AsyncClient, db_session: AsyncSession):
    headers = await _doctor(client, db_session, "multiideas@example.com")
    recorder = _Recorder()
    with patch("app.api.v1.endpoints.projects.get_content_generation_provider", return_value=recorder):
        response = await client.post(
            "/api/v1/projects/ideas", json={"topic": "BP", "content_types": ["Carousel", "Video script"]}, headers=headers,
        )
    assert response.status_code == 200, response.text
    assert recorder.ideas == ["Carousel and Video script"]
