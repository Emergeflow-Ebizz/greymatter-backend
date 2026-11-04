import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.project import ContentAsset, ContentProject
from app.models.usage import UsageLedgerEntry, UsageQuota
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions


async def _create_project(client: AsyncClient, token: str, content_type: str = "All") -> dict:
    response = await client.post(
        "/api/v1/projects",
        json={"name": "Heart health 101", "topic": "Managing cholesterol", "content_type": content_type},
        headers=auth_headers(token),
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_create_project_persists_row_with_mock_strategy(
    client: AsyncClient, db_session: AsyncSession
):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email="proj1@example.com")
    project = await _create_project(client, body["access_token"])

    assert project["status"] == "Draft"
    assert project["strategy_text"]  # mock provider always returns non-empty text
    assert project["assets"] == []

    row = (await db_session.execute(select(ContentProject).where(ContentProject.id == project["id"]))).scalar_one()
    assert row.doctor_id == body["doctor"]["id"]
    assert row.topic == "Managing cholesterol"


@pytest.mark.asyncio
async def test_approve_strategy_generates_every_asset_but_the_image_set_and_spends_usage(
    client: AsyncClient, db_session: AsyncSession
):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email="proj2@example.com")
    token = body["access_token"]
    doctor_id = body["doctor"]["id"]
    project = await _create_project(client, token)

    response = await client.post(f"/api/v1/projects/{project['id']}/strategy/approve", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    approved = response.json()

    assert approved["strategy_approved"] is True
    assert approved["status"] == "In Review"
    # "All" leaves the standalone image set out for now: the carousel's backgrounds are its pictures.
    assert {a["key"] for a in approved["assets"]} == {"carousel", "reel", "script", "caption", "post"}
    assert all(a["status"] == "ready" for a in approved["assets"])
    assert all(a["content"] is not None for a in approved["assets"])

    asset_rows = (
        await db_session.execute(select(ContentAsset).where(ContentAsset.project_id == project["id"]))
    ).scalars().all()
    assert len(asset_rows) == 5

    quota = (await db_session.execute(select(UsageQuota).where(UsageQuota.doctor_id == doctor_id))).scalar_one()
    assert quota.credits_used == 12
    assert quota.images_used == 4

    ledger = (
        await db_session.execute(select(UsageLedgerEntry).where(UsageLedgerEntry.doctor_id == doctor_id))
    ).scalars().all()
    assert len(ledger) == 1
    assert ledger[0].reference == f"project:{project['id']}"


@pytest.mark.parametrize(
    ("content_type", "keys"),
    [
        ("Carousel", {"carousel", "caption"}),
        ("Single Post", {"post", "caption"}),
        ("Reel content", {"reel", "caption"}),
        ("Video script", {"script", "caption"}),
        ("Images", {"images"}),
    ],
)
@pytest.mark.asyncio
async def test_a_single_content_type_generates_only_its_own_assets(
    client: AsyncClient, db_session: AsyncSession, content_type: str, keys: set[str]
):
    from unittest.mock import patch

    from app.services.providers.content_generation.mock_provider import MockContentGenerationProvider
    from app.services.providers.image_generation.mock_provider import MockImageGenerationProvider

    class Recorder(MockContentGenerationProvider):
        parts = None

        async def generate_content_package(self, *args, parts=(), **kwargs):
            Recorder.parts = set(parts)
            return await super().generate_content_package(*args, parts=parts, **kwargs)

    class CountingImages(MockImageGenerationProvider):
        rendered = 0

        async def generate_images_from_specs(self, specs):
            CountingImages.rendered += len(specs)
            return await super().generate_images_from_specs(specs)

        async def render_images(self, specs):
            CountingImages.rendered += len(specs)
            return await super().render_images(specs)

    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email=f"type-{content_type.replace(' ', '-').lower()}@example.com")
    token = body["access_token"]
    project = await _create_project(client, token, content_type)

    with (
        patch("app.api.v1.endpoints.projects.get_content_generation_provider", return_value=Recorder()),
        patch("app.api.v1.endpoints.projects.get_image_generation_provider", return_value=CountingImages()),
    ):
        response = await client.post(f"/api/v1/projects/{project['id']}/strategy/approve", headers=auth_headers(token))

    assert response.status_code == 200, response.text
    assets = response.json()["assets"]
    assert {a["key"] for a in assets} == keys
    assert all(a["status"] == "ready" and a["content"] for a in assets)
    assert {k.value for k in Recorder.parts} == keys  # the model was asked for nothing else
    # Images only for what the type shows: 1 panorama behind all 4 slides, 1 post image, 4 images, or none.
    assert CountingImages.rendered == {"Carousel": 1, "Single Post": 1, "Images": 4}.get(content_type, 0)

    other = next(k for k in ("carousel", "images", "post", "script") if k not in keys)
    missing = await client.post(f"/api/v1/projects/{project['id']}/assets/{other}/regenerate", headers=auth_headers(token))
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_approve_strategy_twice_conflicts(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email="proj3@example.com")
    token = body["access_token"]
    project = await _create_project(client, token)

    first = await client.post(f"/api/v1/projects/{project['id']}/strategy/approve", headers=auth_headers(token))
    assert first.status_code == 200
    second = await client.post(f"/api/v1/projects/{project['id']}/strategy/approve", headers=auth_headers(token))
    assert second.status_code == 409


@pytest.mark.asyncio
async def test_full_review_approve_export_flow_persists_each_transition(
    client: AsyncClient, db_session: AsyncSession
):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email="proj4@example.com")
    token = body["access_token"]
    project = await _create_project(client, token)
    headers = auth_headers(token)

    await client.post(f"/api/v1/projects/{project['id']}/strategy/approve", headers=headers)

    reviewed = await client.post(f"/api/v1/projects/{project['id']}/review", json={"reviewed": True}, headers=headers)
    assert reviewed.status_code == 200
    assert reviewed.json()["reviewed"] is True

    approved = await client.post(f"/api/v1/projects/{project['id']}/approve", headers=headers)
    assert approved.status_code == 200
    assert approved.json()["status"] == "Approved"

    exported = await client.post(
        f"/api/v1/projects/{project['id']}/export", json={"destinations": ["device"]}, headers=headers
    )
    assert exported.status_code == 200
    assert exported.json()["status"] == "Exported"

    row = (await db_session.execute(select(ContentProject).where(ContentProject.id == project["id"]))).scalar_one()
    assert row.status.value == "Exported"
    assert row.reviewed is True


@pytest.mark.asyncio
async def test_approve_content_requires_review_first(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email="proj5@example.com")
    token = body["access_token"]
    project = await _create_project(client, token)
    headers = auth_headers(token)

    await client.post(f"/api/v1/projects/{project['id']}/strategy/approve", headers=headers)
    response = await client.post(f"/api/v1/projects/{project['id']}/approve", headers=headers)
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_project_not_visible_to_a_different_doctor(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    owner = await register_doctor(client, email="owner@example.com")
    other = await register_doctor(client, email="other@example.com")
    project = await _create_project(client, owner["access_token"])

    response = await client.get(f"/api/v1/projects/{project['id']}", headers=auth_headers(other["access_token"]))
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_list_projects_filters_by_status(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email="proj6@example.com")
    token = body["access_token"]
    await _create_project(client, token)

    draft_only = await client.get("/api/v1/projects?status_filter=Draft", headers=auth_headers(token))
    assert draft_only.status_code == 200
    assert len(draft_only.json()) == 1

    approved_only = await client.get("/api/v1/projects?status_filter=Approved", headers=auth_headers(token))
    assert approved_only.status_code == 200
    assert approved_only.json() == []


async def _approved(client: AsyncClient, db_session: AsyncSession, email: str, content_type: str = "Carousel"):
    await seed_plan_definitions(db_session)
    token = (await register_doctor(client, email=email))["access_token"]
    project = await _create_project(client, token, content_type)
    approved = await client.post(f"/api/v1/projects/{project['id']}/strategy/approve", headers=auth_headers(token))
    assert approved.status_code == 200, approved.text
    return token, approved.json()


@pytest.mark.asyncio
async def test_carousel_slides_share_one_ai_panorama_filed_in_the_studio_library(
    client: AsyncClient, db_session: AsyncSession, fake_storage
):
    from app.models.project import ProjectStudioImage

    _, project = await _approved(client, db_session, "panorama@example.com")
    slides = next(a for a in project["assets"] if a["key"] == "carousel")["content"]["slides"]

    backgrounds = [s["background_image"] for s in slides]
    assert {b["image_id"] for b in backgrounds} == {backgrounds[0]["image_id"]}  # one picture behind all 4
    assert [(b["span"], b["part"]) for b in backgrounds] == [(4, 0), (4, 1), (4, 2), (4, 3)]
    assert all(b["tone"] == "dark" for b in backgrounds)
    row = (await db_session.execute(select(ProjectStudioImage))).scalar_one()
    assert row.generated and row.id == backgrounds[0]["image_id"] and row.storage_key in fake_storage.objects


@pytest.mark.asyncio
async def test_regenerating_the_carousel_replaces_its_old_ai_background(
    client: AsyncClient, db_session: AsyncSession, fake_storage
):
    from app.models.project import ProjectStudioImage

    token, project = await _approved(client, db_session, "regen-bg@example.com")
    old = (await db_session.execute(select(ProjectStudioImage))).scalar_one()
    old_id, old_key = old.id, old.storage_key

    response = await client.post(f"/api/v1/projects/{project['id']}/assets/carousel/regenerate", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    slides = next(a for a in response.json()["assets"] if a["key"] == "carousel")["content"]["slides"]
    db_session.expire_all()
    rows = (await db_session.execute(select(ProjectStudioImage))).scalars().all()
    assert [r.id for r in rows] == [slides[0]["background_image"]["image_id"]] != [old_id]
    assert old_key not in fake_storage.objects and old_key in fake_storage.deleted


@pytest.mark.asyncio
async def test_regenerate_all_remakes_every_asset_in_one_content_call_and_reopens_review(
    client: AsyncClient, db_session: AsyncSession, fake_storage
):
    from unittest.mock import patch

    from app.services.providers.content_generation.mock_provider import MockContentGenerationProvider

    class Counting(MockContentGenerationProvider):
        packages = 0

        async def generate_content_package(self, *args, **kwargs):
            Counting.packages += 1
            return await super().generate_content_package(*args, **kwargs)

    token, project = await _approved(client, db_session, "regen-all@example.com", "All")
    await client.post(f"/api/v1/projects/{project['id']}/review", json={"reviewed": True}, headers=auth_headers(token))

    with patch("app.api.v1.endpoints.projects.get_content_generation_provider", return_value=Counting()):
        response = await client.post(f"/api/v1/projects/{project['id']}/regenerate", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    body = response.json()
    assert Counting.packages == 1
    assert {a["key"] for a in body["assets"]} == {a["key"] for a in project["assets"]}
    assert all(a["status"] == "ready" and a["content"] for a in body["assets"])
    assert body["status"] == "In Review" and body["reviewed"] is False


@pytest.mark.asyncio
async def test_regenerate_all_needs_generated_content(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    token = (await register_doctor(client, email="regen-none@example.com"))["access_token"]
    project = await _create_project(client, token)
    response = await client.post(f"/api/v1/projects/{project['id']}/regenerate", headers=auth_headers(token))
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_the_video_script_runs_as_long_as_chosen(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    token = (await register_doctor(client, email="duration@example.com"))["access_token"]

    def create(types, seconds):
        return client.post(
            "/api/v1/projects", headers=auth_headers(token),
            json={"name": "BP", "topic": "Blood pressure basics", "content_types": types, "video_seconds": seconds},
        )

    too_long = await create(["Video script"], 900)
    assert too_long.status_code == 422

    carousel = await create(["Carousel"], 150)
    assert carousel.json()["video_seconds"] is None  # no video script: nothing to time

    project = (await create(["Video script"], 150)).json()
    assert project["video_seconds"] == 150
    approved = await client.post(f"/api/v1/projects/{project['id']}/strategy/approve", headers=auth_headers(token))
    assert approved.status_code == 200, approved.text
    beats = next(a for a in approved.json()["assets"] if a["key"] == "script")["content"]["beats"]
    assert beats[-1]["t"].endswith("-150s") and len(beats) == 9

    regenerated = await client.post(f"/api/v1/projects/{project['id']}/assets/script/regenerate", headers=auth_headers(token))
    assert next(a for a in regenerated.json()["assets"] if a["key"] == "script")["content"]["beats"][-1]["t"].endswith("-150s")


@pytest.mark.asyncio
async def test_a_carousel_is_written_with_the_chosen_number_of_slides(client: AsyncClient, db_session: AsyncSession, fake_storage):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email="slides7@example.com")
    headers = auth_headers(body["access_token"])
    response = await client.post(
        "/api/v1/projects", json={"name": "BP", "topic": "Blood pressure", "content_type": "Carousel", "slide_count": 7}, headers=headers
    )
    assert response.status_code == 201, response.text
    project = response.json()
    assert project["slide_count"] == 7

    approved = await client.post(f"/api/v1/projects/{project['id']}/strategy/approve", headers=headers)
    slides = next(a for a in approved.json()["assets"] if a["key"] == "carousel")["content"]["slides"]
    assert len(slides) == 7  # the closing contact slide is drawn on top, not written or counted

    # Regenerating keeps the count.
    again = await client.post(f"/api/v1/projects/{project['id']}/assets/carousel/regenerate", headers=headers)
    assert len(next(a for a in again.json()["assets"] if a["key"] == "carousel")["content"]["slides"]) == 7


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [1, 11])
async def test_slide_count_is_two_to_ten(client: AsyncClient, db_session: AsyncSession, count: int):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email=f"slides{count}@example.com")
    response = await client.post(
        "/api/v1/projects", json={"name": "BP", "topic": "Blood pressure", "content_type": "Carousel", "slide_count": count},
        headers=auth_headers(body["access_token"]),
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_slide_count_defaults_to_four_and_only_with_a_carousel(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email="slidesdefault@example.com")
    assert (await _create_project(client, body["access_token"], "Carousel"))["slide_count"] == 4
    reel = await client.post(
        "/api/v1/projects", json={"name": "BP", "topic": "Blood pressure", "content_type": "Reel content", "slide_count": 6},
        headers=auth_headers(body["access_token"]),
    )
    assert reel.json()["slide_count"] is None
