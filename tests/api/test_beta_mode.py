"""Beta testing: plans and billing are off. Every feature is open, no limit applies, and
upgrading is refused, while what was used is still recorded."""

import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.usage import UsageQuota
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions


@pytest.mark.asyncio
async def test_the_beta_opens_every_feature_without_limits(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "beta_mode", True)
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email="beta@example.com")
    headers = auth_headers(body["access_token"])
    assert body["doctor"]["plan_tier"] == "FREE" and body["doctor"]["beta"] is True

    # A Pro language and every template, on the Free plan.
    ideas = await client.post(
        "/api/v1/projects/ideas",
        json={"topic": "Blood pressure", "content_type": "Carousel", "audience": "Adults", "tone": "Calm", "language": "Hindi"},
        headers=headers,
    )
    assert ideas.status_code == 200, ideas.text
    templates = (await client.get("/api/v1/templates", headers=headers)).json()
    assert all(t["unlocked"] for t in templates)

    # Past the monthly limit, generation still goes ahead.
    await client.get("/api/v1/plans/usage", headers=headers)  # makes the quota row
    await db_session.execute(update(UsageQuota).where(UsageQuota.doctor_id == body["doctor"]["id"]).values(credits_used=10_000))
    await db_session.commit()
    project = await client.post(
        "/api/v1/projects",
        json={"name": "BP", "topic": "Blood pressure", "content_type": "Carousel", "audience": "Adults", "tone": "Calm",
              "language": "Hindi"},
        headers=headers,
    )
    assert project.status_code == 201, project.text
    weekly = await client.get("/api/v1/weekly-plan", headers=headers)
    day_id = weekly.json()["days"][0]["id"]
    assert (await client.post(f"/api/v1/weekly-plan/days/{day_id}/regenerate", headers=headers)).status_code == 200

    usage = (await client.get("/api/v1/plans/usage", headers=headers)).json()
    assert usage["beta"] is True and usage["credits_used"] > 10_000  # still recorded

    checkout = await client.post("/api/v1/billing/checkout", json={"target_tier": "PRO"}, headers=headers)
    assert checkout.status_code == 403 and "disabled for beta testers" in checkout.json()["detail"]
