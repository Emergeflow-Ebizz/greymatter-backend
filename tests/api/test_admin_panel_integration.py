"""What this app does for the admin panel (docore-admin-backend): records AI calls with
their cost and every publish or download, lets the admin retry a project's generation,
and follows the plan settings made there. Mock providers and fake clients; nothing is
really generated or published."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import anthropic
import httpx2
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.admin_shared import AIUsageEvent, PlanSettings, PublishEvent
from app.services import admin_events
from app.services.providers.content_generation.anthropic_provider import AnthropicContentProvider
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions


async def _draft(client: AsyncClient, db_session: AsyncSession, email: str):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email=email)
    headers = auth_headers(body["access_token"])
    project = await client.post(
        "/api/v1/projects", json={"name": "BP", "topic": "Blood pressure basics", "content_type": "Carousel"}, headers=headers,
    )
    assert project.status_code in (200, 201), project.text
    return headers, project.json()["id"]


async def _usage(client: AsyncClient, headers: dict) -> dict:
    return (await client.get("/api/v1/plans/usage", headers=headers)).json()


def _caption_client(response) -> MagicMock:
    client = MagicMock()
    client.messages.create = AsyncMock(return_value=response) if not isinstance(response, Exception) else AsyncMock(side_effect=response)
    return client


# ---------- AI usage ----------

@pytest.mark.asyncio
async def test_each_ai_call_is_recorded_with_its_tokens_and_cost(db_session: AsyncSession):
    usage = SimpleNamespace(input_tokens=1000, output_tokens=500, cache_creation_input_tokens=0, cache_read_input_tokens=0)
    block = SimpleNamespace(type="tool_use", name="submit_caption", input={"caption": "Know your numbers.", "hashtags": []})
    client = _caption_client(SimpleNamespace(content=[block], stop_reason="tool_use", usage=usage))
    provider = AnthropicContentProvider(api_key="sk-ant-test", model="claude-sonnet-5-5", client=client)

    admin_events.attribute(doctor_id=7, project_id=9)
    await provider.generate_caption("Blood pressure basics", "English")

    row = (await db_session.execute(select(AIUsageEvent))).scalar_one()
    assert (row.doctor_id, row.project_id, row.provider, row.model, row.kind) == (7, 9, "anthropic", "claude-sonnet-5-5", "text")
    assert row.operation == "submit_caption" and row.succeeded is True and row.error is None
    assert (row.input_tokens, row.output_tokens) == (1000, 500)
    # $2 per million input tokens and $10 per million output tokens.
    assert row.cost == Decimal("0.007")


@pytest.mark.asyncio
async def test_a_failed_ai_call_is_recorded_as_failed(db_session: AsyncSession):
    timeout = anthropic.APITimeoutError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    provider = AnthropicContentProvider(api_key="sk-ant-test", model="claude-sonnet-5-5", client=_caption_client(timeout))

    with pytest.raises(anthropic.APITimeoutError):
        await provider.generate_caption("Blood pressure basics", "English")

    row = (await db_session.execute(select(AIUsageEvent))).scalar_one()
    assert row.succeeded is False and row.error and row.cost == 0


def test_cost_counts_cached_tokens_and_web_searches():
    usage = SimpleNamespace(
        input_tokens=100, output_tokens=0, cache_creation_input_tokens=1000, cache_read_input_tokens=10_000,
        server_tool_use=SimpleNamespace(web_search_requests=2),
    )
    tokens_in, tokens_out, cost = admin_events.text_call_cost("claude-sonnet-5-5", usage)
    assert (tokens_in, tokens_out) == (11_100, 0)
    # 100 x $2 + 1,000 x $2.50 (cache write) + 10,000 x $0.10 (cache read), per million; plus 2 searches at $0.01.
    assert cost == Decimal("0.0237")


def test_an_unknown_model_costs_nothing_rather_than_failing():
    usage = SimpleNamespace(input_tokens=10, output_tokens=10)
    assert admin_events.text_call_cost("some-new-model", usage)[2] == 0


# ---------- Publishing ----------

@pytest.mark.asyncio
async def test_downloads_and_publishes_are_recorded(client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch):
    # One export to two destinations, so both kinds of event are recorded in one go.
    monkeypatch.setattr(settings, "single_export_destination", False)
    headers, project_id = await _draft(client, db_session, "publish@example.com")
    assert (await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)).status_code == 200
    assert (await client.post(f"/api/v1/projects/{project_id}/review", json={"reviewed": True}, headers=headers)).status_code == 200
    assert (await client.post(f"/api/v1/projects/{project_id}/approve", headers=headers)).status_code == 200

    response = await client.post(f"/api/v1/projects/{project_id}/export", json={"destinations": ["device", "instagram"]}, headers=headers)
    assert response.status_code == 200, response.text

    rows = (await db_session.execute(select(PublishEvent).order_by(PublishEvent.id))).scalars().all()
    assert [(r.destination, r.status, r.content_type, r.project_id) for r in rows] == [
        ("device", "downloaded", "carousel", project_id),
        ("instagram", "published", "carousel", project_id),
    ]
    assert rows[1].remote_id


# ---------- Admin retry ----------

@pytest.mark.asyncio
async def test_the_admin_can_retry_a_generation_without_charging_the_doctor(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "internal_api_key", "test-internal-key")
    headers, project_id = await _draft(client, db_session, "retry@example.com")
    before = await _usage(client, headers)

    response = await client.post(
        f"/api/v1/internal/projects/{project_id}/retry-generation", headers={"X-Internal-Key": "test-internal-key"}
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"project_id": project_id, "status": "In Review", "first_generation": True}
    project = (await client.get(f"/api/v1/projects/{project_id}", headers=headers)).json()
    assert project["strategy_approved"] is True and {a["status"] for a in project["assets"]} == {"ready"}
    assert await _usage(client, headers) == before

    # Retrying again regenerates the content that is there.
    again = await client.post(
        f"/api/v1/internal/projects/{project_id}/retry-generation", headers={"X-Internal-Key": "test-internal-key"}
    )
    assert again.status_code == 200 and again.json()["first_generation"] is False


@pytest.mark.asyncio
async def test_approved_content_is_never_regenerated_by_a_retry(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "internal_api_key", "test-internal-key")
    headers, project_id = await _draft(client, db_session, "approved@example.com")
    await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)
    await client.post(f"/api/v1/projects/{project_id}/review", json={"reviewed": True}, headers=headers)
    await client.post(f"/api/v1/projects/{project_id}/approve", headers=headers)

    response = await client.post(
        f"/api/v1/internal/projects/{project_id}/retry-generation", headers={"X-Internal-Key": "test-internal-key"}
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_internal_endpoints_need_the_shared_key(client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "internal_api_key", "")
    assert (await client.post("/api/v1/internal/projects/1/retry-generation", headers={"X-Internal-Key": "x"})).status_code == 404

    monkeypatch.setattr(settings, "internal_api_key", "test-internal-key")
    assert (await client.post("/api/v1/internal/projects/1/retry-generation")).status_code == 401
    assert (await client.post("/api/v1/internal/projects/1/retry-generation", headers={"X-Internal-Key": "wrong"})).status_code == 401
    # A doctor's own sign-in is no substitute.
    headers, _ = await _draft(client, db_session, "notadmin@example.com")
    assert (await client.post("/api/v1/internal/projects/1/retry-generation", headers=headers)).status_code == 401


# ---------- Plans ----------

@pytest.mark.asyncio
async def test_plans_show_the_admins_features_and_a_hidden_plan_cant_be_bought(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    db_session.add_all([
        PlanSettings(tier="PRO", display_name="Pro Plus", features=["Priority generation"], is_available=True),
        PlanSettings(tier="PREMIUM", display_name="Premium", features=[], is_available=False),
    ])
    await db_session.commit()

    plans = {p["tier"]: p for p in (await client.get("/api/v1/plans")).json()}
    assert plans["PRO"]["display_name"] == "Pro Plus" and plans["PRO"]["features"] == ["Priority generation"]
    assert plans["PREMIUM"]["available"] is False
    assert plans["FREE"]["available"] is True and plans["FREE"]["features"] == []

    body = await register_doctor(client, email="buyer@example.com")
    response = await client.post("/api/v1/billing/checkout", json={"target_tier": "PREMIUM"}, headers=auth_headers(body["access_token"]))
    assert response.status_code == 409
