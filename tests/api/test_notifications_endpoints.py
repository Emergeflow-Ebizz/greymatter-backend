import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.notification import Notification
from tests.api.helpers import auth_headers, register_doctor


async def _seed_notifications(db_session: AsyncSession, doctor_id: int, unread: int, read: int) -> None:
    db_session.add_all(
        [Notification(doctor_id=doctor_id, text=f"unread {i}", go_target="review") for i in range(unread)]
        + [Notification(doctor_id=doctor_id, text=f"read {i}", read=True) for i in range(read)]
    )
    await db_session.commit()


@pytest.mark.asyncio
async def test_unread_count_counts_only_the_callers_unread(client: AsyncClient, db_session: AsyncSession):
    me = await register_doctor(client, email="n1@example.com")
    other = await register_doctor(client, email="n1other@example.com")
    await _seed_notifications(db_session, me["doctor"]["id"], unread=3, read=2)
    await _seed_notifications(db_session, other["doctor"]["id"], unread=5, read=0)

    response = await client.get("/api/v1/notifications/unread-count", headers=auth_headers(me["access_token"]))
    assert response.status_code == 200
    assert response.json() == {"unread": 3}


@pytest.mark.asyncio
async def test_read_all_marks_only_the_callers_notifications(client: AsyncClient, db_session: AsyncSession):
    me = await register_doctor(client, email="n2@example.com")
    other = await register_doctor(client, email="n2other@example.com")
    await _seed_notifications(db_session, me["doctor"]["id"], unread=3, read=1)
    await _seed_notifications(db_session, other["doctor"]["id"], unread=2, read=0)

    response = await client.post("/api/v1/notifications/read-all", headers=auth_headers(me["access_token"]))
    assert response.status_code == 200
    items = response.json()
    assert len(items) == 4 and all(n["read"] for n in items)

    count = await client.get("/api/v1/notifications/unread-count", headers=auth_headers(me["access_token"]))
    assert count.json() == {"unread": 0}
    other_rows = (
        await db_session.execute(select(Notification).where(Notification.doctor_id == other["doctor"]["id"]))
    ).scalars().all()
    assert not any(n.read for n in other_rows)


@pytest.mark.asyncio
async def test_notification_list_keeps_existing_fields_and_adds_project_id(client: AsyncClient, db_session: AsyncSession):
    me = await register_doctor(client, email="n3@example.com")
    await _seed_notifications(db_session, me["doctor"]["id"], unread=1, read=0)

    items = (await client.get("/api/v1/notifications", headers=auth_headers(me["access_token"]))).json()
    assert items[0]["project_id"] is None
    assert set(items[0]) >= {"id", "text", "action_label", "go_target", "read", "created_at"}


@pytest.mark.asyncio
async def test_new_notification_routes_require_authentication(client: AsyncClient):
    assert (await client.get("/api/v1/notifications/unread-count")).status_code == 401
    assert (await client.post("/api/v1/notifications/read-all")).status_code == 401
