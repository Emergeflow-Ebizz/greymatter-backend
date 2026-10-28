"""When generation fails (the image or writing service busy, or anything unexpected) the
doctor gets a message they can read, nothing is charged, and nothing is left "generating":
the same button simply works again. Mock providers that fail on purpose; nothing is
really generated."""

from unittest.mock import patch

import anthropic
import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.providers.content_generation.mock_provider import MockContentGenerationProvider
from app.services.providers.image_generation.base import ImageGenerationError
from app.services.providers.image_generation.mock_provider import MockImageGenerationProvider
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions


class _BusyImages(MockImageGenerationProvider):
    async def render_images(self, specs):
        raise ImageGenerationError("The image service is busy right now, so the pictures couldn't be made. Nothing was saved or charged.")

    async def generate_images_from_specs(self, specs):
        return await self.render_images(specs)


class _TimedOutWriter(MockContentGenerationProvider):
    async def generate_content_package(self, *args, **kwargs):
        raise anthropic.APITimeoutError(request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))


class _BrokenWriter(MockContentGenerationProvider):
    async def generate_content_package(self, *args, **kwargs):
        raise KeyError("something nobody expected")


async def _draft(client: AsyncClient, db_session: AsyncSession, email: str, content_type: str = "All"):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email=email)
    headers = auth_headers(body["access_token"])
    project = await client.post(
        "/api/v1/projects", json={"name": "BP", "topic": "Blood pressure basics", "content_type": content_type}, headers=headers,
    )
    return headers, project.json()["id"]


async def _usage(client, headers):
    return (await client.get("/api/v1/plans/usage", headers=headers)).json()


@pytest.mark.asyncio
async def test_a_busy_image_service_charges_nothing_and_leaves_nothing_stuck(client: AsyncClient, db_session: AsyncSession):
    headers, project_id = await _draft(client, db_session, "busyimg@example.com")
    before = await _usage(client, headers)

    with patch("app.api.v1.endpoints.projects.get_image_generation_provider", return_value=_BusyImages()):
        response = await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)

    assert response.status_code == 502
    assert response.json() == {
        "detail": "The image service is busy right now, so the pictures couldn't be made. Nothing was saved or charged.",
        "code": "image_service",
    }
    project = (await client.get(f"/api/v1/projects/{project_id}", headers=headers)).json()
    assert project["strategy_approved"] is False and project["status"] == "Draft" and project["assets"] == []
    assert await _usage(client, headers) == before

    # The same button works once the service is back.
    response = await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "In Review"
    assert {a["status"] for a in response.json()["assets"]} == {"ready"}


@pytest.mark.asyncio
async def test_a_writing_timeout_is_a_readable_message(client: AsyncClient, db_session: AsyncSession):
    headers, project_id = await _draft(client, db_session, "timeout@example.com")
    with patch("app.api.v1.endpoints.projects.get_content_generation_provider", return_value=_TimedOutWriter()):
        response = await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)
    assert response.status_code == 502
    assert "writing service is busy" in response.json()["detail"] and "Nothing was saved or charged" in response.json()["detail"]
    assert (await client.get(f"/api/v1/projects/{project_id}", headers=headers)).json()["strategy_approved"] is False


@pytest.mark.asyncio
async def test_an_unexpected_error_still_reaches_the_browser(client: AsyncClient, db_session: AsyncSession):
    headers, project_id = await _draft(client, db_session, "unexpected@example.com")
    before = await _usage(client, headers)
    with patch("app.api.v1.endpoints.projects.get_content_generation_provider", return_value=_BrokenWriter()):
        response = await client.post(
            f"/api/v1/projects/{project_id}/strategy/approve", headers={**headers, "Origin": "http://localhost:3000"},
        )
    # A JSON answer with CORS headers, not a bare 500 the browser reports as "Can't reach the server".
    assert response.status_code == 500
    assert response.json()["code"] == "server_error" and "Nothing was saved or charged" in response.json()["detail"]
    assert response.headers.get("access-control-allow-origin") in ("*", "http://localhost:3000")
    assert await _usage(client, headers) == before
    assert (await client.get(f"/api/v1/projects/{project_id}", headers=headers)).json()["status"] == "Draft"


@pytest.mark.asyncio
async def test_a_failed_regeneration_keeps_the_content_and_charges_nothing(client: AsyncClient, db_session: AsyncSession):
    headers, project_id = await _draft(client, db_session, "regenfail@example.com", content_type="Carousel")
    approved = (await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)).json()
    before = await _usage(client, headers)

    with patch("app.api.v1.endpoints.projects.get_image_generation_provider", return_value=_BusyImages()):
        everything = await client.post(f"/api/v1/projects/{project_id}/regenerate", headers=headers)
        carousel = await client.post(f"/api/v1/projects/{project_id}/assets/carousel/regenerate", headers=headers)

    assert everything.status_code == carousel.status_code == 502
    after = (await client.get(f"/api/v1/projects/{project_id}", headers=headers)).json()
    assert after["assets"] == approved["assets"]  # exactly what it had, nothing "generating"
    assert await _usage(client, headers) == before
