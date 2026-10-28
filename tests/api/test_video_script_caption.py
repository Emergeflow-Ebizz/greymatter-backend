"""A video script comes with a caption, and a video-script project made before that can add
one. Mock providers only: nothing is really generated."""

import pytest
from httpx import AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import AssetKey
from app.models.project import ContentAsset
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions


async def _video_project(client: AsyncClient, db_session: AsyncSession, email: str):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email=email)
    headers = auth_headers(body["access_token"])
    project = await client.post(
        "/api/v1/projects", json={"name": "BP", "topic": "Blood pressure basics", "content_type": "Video script"}, headers=headers,
    )
    project_id = project.json()["id"]
    approved = await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)
    assert approved.status_code == 200, approved.text
    return headers, project_id, approved.json()


@pytest.mark.asyncio
async def test_a_video_script_comes_with_a_caption(client: AsyncClient, db_session: AsyncSession):
    _, _, project = await _video_project(client, db_session, "videocap@example.com")
    assets = {a["key"]: a for a in project["assets"]}
    assert set(assets) == {"script", "caption"}
    assert assets["script"]["content"]["beats"] and assets["caption"]["content"]["caption"]


@pytest.mark.asyncio
async def test_an_older_video_project_can_add_its_caption(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, _ = await _video_project(client, db_session, "oldvideo@example.com")
    # As projects made before captions came with scripts: the script only.
    await db_session.execute(delete(ContentAsset).where(ContentAsset.project_id == project_id, ContentAsset.key == AssetKey.CAPTION))
    await db_session.commit()
    before = (await client.get("/api/v1/plans/usage", headers=headers)).json()

    response = await client.post(f"/api/v1/projects/{project_id}/assets/caption/regenerate", headers=headers)
    assert response.status_code == 200, response.text
    caption = next(a for a in response.json()["assets"] if a["key"] == "caption")
    assert caption["status"] == "ready" and caption["content"]["caption"]
    after = (await client.get("/api/v1/plans/usage", headers=headers)).json()
    assert after["credits_used"] == before["credits_used"] + 4

    # Only assets the content type has can be added this way.
    response = await client.post(f"/api/v1/projects/{project_id}/assets/carousel/regenerate", headers=headers)
    assert response.status_code == 404
