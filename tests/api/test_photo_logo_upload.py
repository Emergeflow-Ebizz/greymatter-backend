import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.doctor import Doctor
from tests.api.helpers import PNG_BYTES, FakeStorageProvider, auth_headers, register_doctor

@pytest.mark.asyncio
async def test_upload_photo_stores_a_bare_key_not_a_url(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider
):
    body = await register_doctor(client, email="photo1@example.com")
    doctor_id = body["doctor"]["id"]
    headers = auth_headers(body["access_token"])

    response = await client.post(
        "/api/v1/users/me/photo", headers=headers, files={"file": ("photo.png", PNG_BYTES, "image/png")}
    )
    assert response.status_code == 200, response.text
    data = response.json()

    # The API response is a resolved, displayable URL...
    assert data["photo_url"] == next(
        f"https://fake.test/presigned/{k}" for k in fake_storage.objects if k.startswith(f"doctor-photos/{doctor_id}/")
    )

    # ...but what's actually persisted in Postgres is the bare storage key, not a URL.
    row = (await db_session.execute(select(Doctor).where(Doctor.id == doctor_id))).scalar_one()
    assert row.photo_url.startswith(f"doctor-photos/{doctor_id}/")
    assert not row.photo_url.startswith("http")
    assert row.photo_url in fake_storage.objects


@pytest.mark.asyncio
async def test_replacing_a_photo_deletes_the_old_object(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider
):
    body = await register_doctor(client, email="photo2@example.com")
    headers = auth_headers(body["access_token"])

    first = await client.post(
        "/api/v1/users/me/photo", headers=headers, files={"file": ("a.png", PNG_BYTES, "image/png")}
    )
    first_key = next(iter(fake_storage.objects))

    second = await client.post(
        "/api/v1/users/me/photo", headers=headers, files={"file": ("b.png", PNG_BYTES, "image/png")}
    )
    assert second.status_code == 200

    assert first_key in fake_storage.deleted
    assert first_key not in fake_storage.objects
    assert len(fake_storage.objects) == 1  # only the replacement remains


@pytest.mark.asyncio
async def test_logo_and_photo_are_independent(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider
):
    body = await register_doctor(client, email="photo3@example.com")
    headers = auth_headers(body["access_token"])

    await client.post("/api/v1/users/me/photo", headers=headers, files={"file": ("p.png", PNG_BYTES, "image/png")})
    logo_response = await client.post(
        "/api/v1/users/me/logo", headers=headers, files={"file": ("l.png", PNG_BYTES, "image/png")}
    )
    data = logo_response.json()

    assert data["photo_url"] is not None
    assert data["logo_url"] is not None
    assert data["photo_url"] != data["logo_url"]
    assert len(fake_storage.objects) == 2  # replacing one never touches the other


@pytest.mark.asyncio
async def test_upload_rejects_disallowed_content_type(client: AsyncClient, fake_storage: FakeStorageProvider):
    body = await register_doctor(client, email="photo4@example.com")
    headers = auth_headers(body["access_token"])

    response = await client.post(
        "/api/v1/users/me/photo", headers=headers, files={"file": ("a.txt", b"not an image", "text/plain")}
    )
    assert response.status_code == 400
    assert fake_storage.objects == {}


@pytest.mark.asyncio
async def test_upload_rejects_oversized_file(client: AsyncClient, fake_storage: FakeStorageProvider):
    body = await register_doctor(client, email="photo5@example.com")
    headers = auth_headers(body["access_token"])

    oversized = b"\x00" * (5 * 1024 * 1024 + 1)
    response = await client.post(
        "/api/v1/users/me/photo", headers=headers, files={"file": ("big.png", oversized, "image/png")}
    )
    assert response.status_code == 400
    assert fake_storage.objects == {}


@pytest.mark.asyncio
async def test_upload_requires_authentication(client: AsyncClient, fake_storage: FakeStorageProvider):
    response = await client.post(
        "/api/v1/users/me/photo", files={"file": ("a.png", PNG_BYTES, "image/png")}
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_legacy_full_url_passes_through_unchanged(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider
):
    """A doctor row written before keys were stored must still display correctly: the
    resolver must not treat an http(s) URL as a storage key. The profile PATCH itself can't
    set the photo (only the upload route can), so the old row is written directly."""
    body = await register_doctor(client, email="photo6@example.com")
    headers = auth_headers(body["access_token"])

    legacy_url = "https://example.com/already-a-real-url.png"
    ignored = await client.patch("/api/v1/users/me", json={"photo_url": legacy_url}, headers=headers)
    assert ignored.status_code == 200 and ignored.json()["photo_url"] is None

    await db_session.execute(update(Doctor).where(Doctor.id == body["doctor"]["id"]).values(photo_url=legacy_url))
    await db_session.commit()
    me = await client.get("/api/v1/users/me", headers=headers)
    assert me.json()["photo_url"] == legacy_url
    assert fake_storage.deleted == []  # never mistaken for one of our own keys
