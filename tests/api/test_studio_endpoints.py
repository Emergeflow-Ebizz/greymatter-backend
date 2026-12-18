import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.doctor import DoctorSession
from tests.api.helpers import auth_headers, register_doctor

_PASSWORD = "Testpass123!"
_CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36"


async def _login(client: AsyncClient, email: str, headers: dict | None = None, **body) -> str:
    response = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": _PASSWORD, **body}, headers=headers or {}
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


async def _web_token(client: AsyncClient, email: str) -> str:
    # Exactly what the web app sends today: device_label "Web browser" from a browser.
    return await _login(client, email, headers={"User-Agent": _CHROME}, device_label="Web browser")


async def _mobile_token(client: AsyncClient, email: str) -> str:
    # What the React Native app's fetch sends on Android today: no label, okhttp agent.
    return await _login(client, email, headers={"User-Agent": "okhttp/4.12.0"})


async def _create_project(client: AsyncClient, token: str) -> int:
    response = await client.post(
        "/api/v1/projects",
        json={"name": "BP basics", "topic": "Blood pressure basics", "content_type": "Carousel"},
        headers=auth_headers(token),
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.mark.asyncio
async def test_login_records_the_client_platform_on_the_session(client: AsyncClient, db_session: AsyncSession):
    await register_doctor(client, email="platform@example.com")
    await _web_token(client, "platform@example.com")
    await _mobile_token(client, "platform@example.com")
    await _login(client, "platform@example.com", client_platform="ios", device_label="iPhone")

    rows = (await db_session.execute(select(DoctorSession).order_by(DoctorSession.id))).scalars().all()
    # register (python-httpx test client) -> unknown, then web, android, explicit ios.
    assert [r.client_platform for r in rows] == ["unknown", "web", "android", "ios"]


@pytest.mark.asyncio
async def test_studio_access_is_available_on_web(client: AsyncClient):
    await register_doctor(client, email="studioweb@example.com")
    token = await _web_token(client, "studioweb@example.com")

    response = await client.get("/api/v1/studio/access", headers=auth_headers(token))
    assert response.status_code == 200
    assert response.json() == {"available": True, "platform": "web", "message": None, "web_url": settings.web_app_url}


@pytest.mark.asyncio
async def test_studio_access_tells_mobile_to_use_the_web(client: AsyncClient):
    await register_doctor(client, email="studiomobile@example.com")
    token = await _mobile_token(client, "studiomobile@example.com")

    body = (await client.get("/api/v1/studio/access", headers=auth_headers(token))).json()
    assert body["available"] is False
    assert body["platform"] == "android"
    assert "web only" in body["message"] and settings.web_app_url in body["message"]


@pytest.mark.asyncio
async def test_studio_workspace_returns_project_doctor_and_brand_settings_on_web(client: AsyncClient):
    await register_doctor(client, email="workspace@example.com", name="Dr Workspace")
    token = await _web_token(client, "workspace@example.com")
    project_id = await _create_project(client, token)

    response = await client.get(f"/api/v1/studio/projects/{project_id}", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["project"]["id"] == project_id
    assert body["doctor"]["name"] == "Dr Workspace"
    assert "brand_preferences" in body["settings"] and "disclaimer_text" in body["settings"]


@pytest.mark.asyncio
async def test_studio_workspace_on_mobile_is_a_403_whose_detail_says_use_the_web(client: AsyncClient):
    await register_doctor(client, email="blocked@example.com")
    project_id = await _create_project(client, await _web_token(client, "blocked@example.com"))
    mobile = await _mobile_token(client, "blocked@example.com")

    response = await client.get(f"/api/v1/studio/projects/{project_id}", headers=auth_headers(mobile))
    assert response.status_code == 403
    body = response.json()
    # `detail` must stay a plain string - the mobile app shows it verbatim in its error alert.
    assert isinstance(body["detail"], str) and "sign in to Grey Matter on the web" in body["detail"]
    assert body["code"] == "web_only" and body["web_url"] == settings.web_app_url


@pytest.mark.asyncio
async def test_a_mobile_session_cannot_claim_web_per_request(client: AsyncClient):
    await register_doctor(client, email="spoof@example.com")
    mobile = await _mobile_token(client, "spoof@example.com")

    response = await client.get(
        "/api/v1/studio/access", headers={**auth_headers(mobile), "X-Client-Platform": "web", "User-Agent": _CHROME}
    )
    assert response.json()["available"] is False


@pytest.mark.asyncio
async def test_an_unknown_session_is_decided_by_the_request(client: AsyncClient):
    # register_doctor's session is 'unknown' (test client agent) - a browser request on it
    # counts as web, a header-less one doesn't.
    body = await register_doctor(client, email="unknownsession@example.com")
    token = body["access_token"]

    plain = await client.get("/api/v1/studio/access", headers=auth_headers(token))
    assert plain.json()["available"] is False
    browser = await client.get("/api/v1/studio/access", headers={**auth_headers(token), "User-Agent": _CHROME})
    assert browser.json()["available"] is True


@pytest.mark.asyncio
async def test_studio_workspace_is_scoped_to_the_callers_projects(client: AsyncClient):
    await register_doctor(client, email="owner@example.com")
    await register_doctor(client, email="intruder@example.com")
    project_id = await _create_project(client, await _web_token(client, "owner@example.com"))
    intruder = await _web_token(client, "intruder@example.com")

    response = await client.get(f"/api/v1/studio/projects/{project_id}", headers=auth_headers(intruder))
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_studio_routes_require_authentication(client: AsyncClient):
    assert (await client.get("/api/v1/studio/access")).status_code == 401
    assert (await client.get("/api/v1/studio/projects/1")).status_code == 401
