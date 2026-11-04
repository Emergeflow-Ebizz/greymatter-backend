import time

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.api.v1.endpoints.weekly_plan import _PLAN_BUILD_LOCK
from app.services import locks
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions


@pytest.mark.asyncio
async def test_a_page_load_waits_only_briefly_while_another_builds_the_week(
    client: AsyncClient, db_session: AsyncSession, test_engine: AsyncEngine, monkeypatch
):
    """One slow build used to make every other request wait on its lock, each holding a
    database connection, until the pool ran out and the API stalled."""
    monkeypatch.setattr(locks, "LOCK_WAIT_SECONDS", 1)
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email="lockwait@example.com")
    headers = auth_headers(body["access_token"])

    async with test_engine.connect() as builder:  # another request, mid-build, holding the lock
        await builder.execute(select(func.pg_advisory_xact_lock(_PLAN_BUILD_LOCK, body["doctor"]["id"])))
        started = time.monotonic()
        busy = await client.get("/api/v1/weekly-plan", headers=headers)
        assert busy.status_code == 503
        assert "still being prepared" in busy.json()["detail"]
        assert time.monotonic() - started < 10
        await builder.rollback()

    # Once the build is done (the lock is free), the week loads as usual.
    ready = await client.get("/api/v1/weekly-plan", headers=headers)
    assert ready.status_code == 200
    assert len(ready.json()["days"]) == 7
