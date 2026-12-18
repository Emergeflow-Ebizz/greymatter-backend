from collections.abc import Sequence
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.projects import MAX_REFERENCE_IMAGE_BYTES, MAX_REFERENCE_IMAGES
from app.models.project import ProjectReferenceImage
from app.services.providers.common import ContentPackage, ReferenceImage
from app.services.providers.content_generation.mock_provider import MockContentGenerationProvider
from tests.api.helpers import PNG_BYTES, FakeStorageProvider, auth_headers, register_doctor, seed_plan_definitions


class RecordingContentProvider(MockContentGenerationProvider):
    """The mock provider, plus a record of the reference images each visual call was handed."""

    def __init__(self) -> None:
        self.received: list[ReferenceImage] | None = None
        self.carousel_received: list[ReferenceImage] | None = None
        self.spec_calls: list[tuple[int, list[ReferenceImage]]] = []
        self.post_received: list[ReferenceImage] | None = None

    async def generate_content_package(self, *args, reference_images: Sequence[ReferenceImage] = (), **kwargs) -> ContentPackage:
        self.received = list(reference_images)
        return await super().generate_content_package(*args, reference_images=reference_images, **kwargs)

    async def generate_carousel_content(self, *args, reference_images: Sequence[ReferenceImage] = (), **kwargs):
        self.carousel_received = list(reference_images)
        return await super().generate_carousel_content(*args, reference_images=reference_images, **kwargs)

    async def generate_post_content(self, *args, reference_images: Sequence[ReferenceImage] = (), **kwargs):
        self.post_received = list(reference_images)
        return await super().generate_post_content(*args, reference_images=reference_images, **kwargs)

    async def generate_image_specs(self, topic, content_type, audience, tone, count, reference_images=()):
        self.spec_calls.append((count, list(reference_images)))
        return await super().generate_image_specs(topic, content_type, audience, tone, count, reference_images)


async def _doctor_with_project(client: AsyncClient, email: str, content_type: str = "All") -> tuple[dict, int]:
    body = await register_doctor(client, email=email)
    headers = auth_headers(body["access_token"])
    project = await client.post(
        "/api/v1/projects",
        json={"name": "BP basics", "topic": "Blood pressure basics", "content_type": content_type},
        headers=headers,
    )
    assert project.status_code == 201, project.text
    return headers, project.json()["id"]


def _upload(client: AsyncClient, project_id: int, headers: dict, data: bytes = PNG_BYTES, content_type: str = "image/png"):
    return client.post(
        f"/api/v1/projects/{project_id}/reference-images",
        files={"file": ("scan.png", data, content_type)},
        headers=headers,
    )


@pytest.mark.asyncio
async def test_upload_stores_the_image_and_returns_it_on_the_project(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider
):
    headers, project_id = await _doctor_with_project(client, "ref1@example.com")

    response = await _upload(client, project_id, headers)
    assert response.status_code == 201, response.text
    images = response.json()["reference_images"]
    assert len(images) == 1
    assert images[0]["original_filename"] == "scan.png" and images[0]["content_type"] == "image/png"
    assert images[0]["url"].startswith("https://fake.test/presigned/reference-images/")
    assert "storage_key" not in images[0]

    row = (await db_session.execute(select(ProjectReferenceImage))).scalar_one()
    assert fake_storage.objects[row.storage_key] == PNG_BYTES
    assert row.size_bytes == len(PNG_BYTES)

    # GET returns it too, alongside every field ProjectOut already had.
    project = (await client.get(f"/api/v1/projects/{project_id}", headers=headers)).json()
    assert len(project["reference_images"]) == 1 and "assets" in project and "strategy_text" in project


@pytest.mark.asyncio
async def test_upload_validates_type_size_and_count(client: AsyncClient, fake_storage: FakeStorageProvider):
    headers, project_id = await _doctor_with_project(client, "ref2@example.com")

    wrong_type = await _upload(client, project_id, headers, data=b"%PDF", content_type="application/pdf")
    assert wrong_type.status_code == 400

    too_big = await _upload(client, project_id, headers, data=b"0" * (MAX_REFERENCE_IMAGE_BYTES + 1))
    assert too_big.status_code == 400 and "3.75MB" in too_big.json()["detail"]

    for _ in range(MAX_REFERENCE_IMAGES):
        assert (await _upload(client, project_id, headers)).status_code == 201
    one_too_many = await _upload(client, project_id, headers)
    assert one_too_many.status_code == 400
    assert not fake_storage.deleted  # rejected uploads never reach storage


@pytest.mark.asyncio
async def test_delete_removes_row_and_stored_object(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider
):
    headers, project_id = await _doctor_with_project(client, "ref3@example.com")
    image_id = (await _upload(client, project_id, headers)).json()["reference_images"][0]["id"]
    key = (await db_session.execute(select(ProjectReferenceImage.storage_key))).scalar_one()

    response = await client.delete(f"/api/v1/projects/{project_id}/reference-images/{image_id}", headers=headers)
    assert response.status_code == 200
    assert response.json()["reference_images"] == []
    assert key in fake_storage.deleted and key not in fake_storage.objects

    missing = await client.delete(f"/api/v1/projects/{project_id}/reference-images/{image_id}", headers=headers)
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_reference_images_reach_the_content_model_on_strategy_approval(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider
):
    await seed_plan_definitions(db_session)
    headers, project_id = await _doctor_with_project(client, "ref4@example.com")
    await _upload(client, project_id, headers)
    jpeg = b"\xff\xd8\xff\xe0" + b"jpeg-bytes"  # uploads are checked by their bytes, so it starts like a real JPEG
    await _upload(client, project_id, headers, data=jpeg, content_type="image/jpeg")

    recorder = RecordingContentProvider()
    with patch("app.api.v1.endpoints.projects.get_content_generation_provider", return_value=recorder):
        response = await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "In Review"

    assert recorder.received is not None
    assert [(i.media_type, i.data) for i in recorder.received] == [("image/png", PNG_BYTES), ("image/jpeg", jpeg)]


@pytest.mark.asyncio
async def test_a_missing_stored_object_is_skipped_not_fatal(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider
):
    await seed_plan_definitions(db_session)
    headers, project_id = await _doctor_with_project(client, "ref5@example.com")
    await _upload(client, project_id, headers)
    fake_storage.objects.clear()  # e.g. removed from the bucket out of band

    recorder = RecordingContentProvider()
    with patch("app.api.v1.endpoints.projects.get_content_generation_provider", return_value=recorder):
        response = await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)
    assert response.status_code == 200
    assert recorder.received == []


@pytest.mark.asyncio
async def test_images_are_locked_once_assets_are_generated(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider
):
    await seed_plan_definitions(db_session)
    headers, project_id = await _doctor_with_project(client, "ref6@example.com")
    image_id = (await _upload(client, project_id, headers)).json()["reference_images"][0]["id"]
    assert (await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)).status_code == 200

    assert (await _upload(client, project_id, headers)).status_code == 409
    locked = await client.delete(f"/api/v1/projects/{project_id}/reference-images/{image_id}", headers=headers)
    assert locked.status_code == 409


@pytest.mark.asyncio
async def test_reference_images_are_scoped_to_the_projects_owner(client: AsyncClient, fake_storage: FakeStorageProvider):
    _, project_id = await _doctor_with_project(client, "refowner@example.com")
    intruder = await register_doctor(client, email="refintruder@example.com")

    response = await _upload(client, project_id, auth_headers(intruder["access_token"]))
    assert response.status_code == 404
    assert not fake_storage.objects


async def _approved_project(client: AsyncClient, db_session: AsyncSession, email: str, with_images: bool,
                            content_type: str = "All"):
    await seed_plan_definitions(db_session)
    headers, project_id = await _doctor_with_project(client, email, content_type)
    if with_images:
        await _upload(client, project_id, headers)
    assert (await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)).status_code == 200
    return headers, project_id


async def _regenerate(client: AsyncClient, project_id: int, key: str, headers: dict, recorder: RecordingContentProvider):
    with patch("app.api.v1.endpoints.projects.get_content_generation_provider", return_value=recorder):
        response = await client.post(f"/api/v1/projects/{project_id}/assets/{key}/regenerate", headers=headers)
    assert response.status_code == 200, response.text
    return next(a for a in response.json()["assets"] if a["key"] == key)


@pytest.mark.asyncio
async def test_regenerating_the_carousel_uses_reference_images(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider
):
    headers, project_id = await _approved_project(client, db_session, "regen1@example.com", with_images=True)
    recorder = RecordingContentProvider()

    asset = await _regenerate(client, project_id, "carousel", headers, recorder)

    assert [(i.media_type, i.data) for i in recorder.carousel_received] == [("image/png", PNG_BYTES)]
    assert asset["status"] == "ready" and len(asset["content"]["slides"]) == 4


@pytest.mark.asyncio
async def test_regenerating_the_image_set_routes_references_through_image_specs(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider
):
    headers, project_id = await _approved_project(client, db_session, "regen-images@example.com", with_images=True,
                                                  content_type="Images")
    recorder = RecordingContentProvider()

    asset = await _regenerate(client, project_id, "images", headers, recorder)

    assert len(recorder.spec_calls) == 1
    spec_count, references = recorder.spec_calls[0]
    assert spec_count == 4 and [i.data for i in references] == [PNG_BYTES]
    assert len(asset["content"]["urls"]) == 4


@pytest.mark.asyncio
async def test_regenerating_the_image_set_without_references_skips_the_text_model(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider
):
    headers, project_id = await _approved_project(client, db_session, "noref-images@example.com", with_images=False,
                                                  content_type="Images")
    recorder = RecordingContentProvider()

    asset = await _regenerate(client, project_id, "images", headers, recorder)

    assert recorder.spec_calls == []
    assert len(asset["content"]["urls"]) == 4


@pytest.mark.asyncio
async def test_regenerating_the_post_rewrites_its_words_with_the_references(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider
):
    headers, project_id = await _approved_project(client, db_session, "regen-post@example.com", with_images=True)
    recorder = RecordingContentProvider()

    asset = await _regenerate(client, project_id, "post", headers, recorder)

    assert [i.data for i in recorder.post_received] == [PNG_BYTES]
    content = asset["content"]
    assert len(content["urls"]) == 1 and content["heading"] and content["body"]


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["caption", "script", "reel"])
async def test_regenerating_text_assets_never_reads_reference_images(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider, key: str
):
    headers, project_id = await _approved_project(client, db_session, f"text-{key}@example.com", with_images=True)
    fake_storage.reads.clear()  # strategy approval legitimately read them
    recorder = RecordingContentProvider()

    asset = await _regenerate(client, project_id, key, headers, recorder)

    assert fake_storage.reads == []
    assert recorder.spec_calls == [] and recorder.carousel_received is None
    assert asset["status"] == "ready"
