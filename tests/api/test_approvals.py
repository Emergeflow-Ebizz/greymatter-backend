"""Doctor approval by email link: send projects together, the doctor approves or asks for
changes on a public page, edits withdraw the ask, and the doctor can skip the email."""

import re
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.approval import ApprovalRequest
from app.models.notification import Notification
from app.models.usage import UsageQuota
from tests.api.helpers import Outbox, auth_headers, register_doctor, seed_plan_definitions


async def _doctor(client: AsyncClient, db_session: AsyncSession, email: str) -> tuple[dict, dict]:
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email=email, name="Dr Kavya Rao")
    return body, auth_headers(body["access_token"])


async def _project(client: AsyncClient, headers: dict, name: str, generate: bool = True) -> int:
    project = await client.post(
        "/api/v1/projects", json={"name": name, "topic": f"{name} basics", "content_type": "Carousel"}, headers=headers
    )
    project_id = project.json()["id"]
    if generate:
        assert (await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)).status_code == 200
    return project_id


async def _send(client: AsyncClient, headers: dict, project_ids: list[int], **extra) -> tuple[dict, str, Outbox]:
    outbox = Outbox()
    with patch("app.api.v1.endpoints.approvals.get_email_provider", return_value=outbox):
        response = await client.post("/api/v1/approvals", json={"project_ids": project_ids, **extra}, headers=headers)
    assert response.status_code == 201, response.text
    token = re.search(r"/review/(\S+)", outbox.sent[-1]["text"]).group(1)
    return response.json(), token, outbox


async def _project_json(client: AsyncClient, headers: dict, project_id: int) -> dict:
    return (await client.get(f"/api/v1/projects/{project_id}", headers=headers)).json()


async def _credits(db_session: AsyncSession, doctor_id: int) -> int:
    await db_session.commit()
    return (await db_session.execute(select(UsageQuota.credits_used).where(UsageQuota.doctor_id == doctor_id))).scalar_one()


@pytest.mark.asyncio
async def test_the_doctor_approves_one_and_asks_for_changes_on_another(client: AsyncClient, db_session: AsyncSession):
    body, headers = await _doctor(client, db_session, "approve@example.com")
    first, second = await _project(client, headers, "Blood pressure"), await _project(client, headers, "Diabetes")

    sent, token, outbox = await _send(
        client, headers, [first, second], email="dr.rao@clinic.in", message="Two posts for next week."
    )
    assert sent["project_ids"] == [first, second] and sent["sent_to"] == "dr.rao@clinic.in"
    assert datetime.fromisoformat(sent["expires_at"]) > datetime.now(timezone.utc) + timedelta(days=13)
    [email] = outbox.sent
    assert email["to"] == "dr.rao@clinic.in" and "Hi Dr Kavya Rao," in email["text"]
    assert "Blood pressure" in email["html"] and "Diabetes" in email["html"] and ">Review content<" in email["html"]
    assert f"{settings.web_app_url}/review/{token}" in email["html"] and "Two posts for next week." in email["text"]
    assert "—" not in email["html"] + email["text"]  # no em dashes
    # Only the token's hash is kept.
    assert token not in {r.token_hash for r in (await db_session.execute(select(ApprovalRequest))).scalars()}

    project = await _project_json(client, headers, first)
    assert project["status"] == "Awaiting Approval" and project["approval_sent_to"] == "dr.rao@clinic.in"
    assert project["approval_requested_at"] is not None and project["approval_comment"] is None

    # The public page needs no sign-in, and shows each project as the studio draws it.
    page = await client.get(f"/api/v1/approvals/review/{token}")
    assert page.status_code == 200, page.text
    review = page.json()
    assert review["doctor"]["name"] == "Dr Kavya Rao" and review["message"] == "Two posts for next week."
    assert [i["project"]["id"] for i in review["items"]] == [first, second]
    assert all(i["decision"] == "pending" and i["comment"] is None for i in review["items"])
    # The page draws slides from the project's assets with the studio's design; the public
    # workspace carries only what drawing needs, never the editable content or the project.
    workspace = review["items"][0]["workspace"]
    assert workspace["design"] and "content" not in workspace and "project" not in workspace
    assert review["items"][0]["project"]["assets"]

    before = await _credits(db_session, body["doctor"]["id"])
    decided = await client.post(f"/api/v1/approvals/review/{token}", json={"decisions": [
        {"project_id": first, "approved": True},
        {"project_id": second, "approved": False, "comment": "Use a simpler second slide."},
    ]})
    assert decided.status_code == 200, decided.text
    items = {i["project"]["id"]: i for i in decided.json()["items"]}
    assert items[first]["decision"] == "approved"
    assert items[second]["decision"] == "changes_requested" and items[second]["comment"] == "Use a simpler second slide."
    assert await _credits(db_session, body["doctor"]["id"]) == before + 3  # the same charge as approving in the app

    approved, changed = await _project_json(client, headers, first), await _project_json(client, headers, second)
    assert approved["status"] == "Approved" and approved["reviewed"] is True and approved["approval_sent_to"] is None
    assert changed["status"] == "In Review" and changed["approval_comment"] == "Use a simpler second slide."
    [note] = (await db_session.execute(select(Notification).where(Notification.doctor_id == body["doctor"]["id"]))).scalars()
    assert (note.text, note.action_label, note.go_target, note.project_id) == (
        "Changes requested on Diabetes", "Open", "project", second,
    )
    assert (await client.post(f"/api/v1/projects/{first}/export", json={"destinations": ["device"]},
                              headers=headers)).status_code == 200

    # Each is decided once.
    again = await client.post(f"/api/v1/approvals/review/{token}", json={"decisions": [{"project_id": first, "approved": True}]})
    assert again.status_code == 409

    # Sending it again clears the change request.
    await _send(client, headers, [second])
    assert (await _project_json(client, headers, second))["approval_comment"] is None


@pytest.mark.asyncio
async def test_unknown_and_expired_links(client: AsyncClient, db_session: AsyncSession):
    _, headers = await _doctor(client, db_session, "expired@example.com")
    project_id = await _project(client, headers, "Asthma")
    _, token, _ = await _send(client, headers, [project_id])

    assert (await client.get("/api/v1/approvals/review/not-a-real-token")).status_code == 404
    await db_session.execute(update(ApprovalRequest).values(expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
    await db_session.commit()
    assert (await client.get(f"/api/v1/approvals/review/{token}")).status_code == 410
    decided = await client.post(f"/api/v1/approvals/review/{token}", json={"decisions": [{"project_id": project_id, "approved": True}]})
    assert decided.status_code == 410
    assert (await _project_json(client, headers, project_id))["status"] == "Awaiting Approval"


@pytest.mark.asyncio
async def test_an_edit_withdraws_the_ask(client: AsyncClient, db_session: AsyncSession):
    _, headers = await _doctor(client, db_session, "void@example.com")
    project_id = await _project(client, headers, "Thyroid")
    _, token, _ = await _send(client, headers, [project_id])

    project = await _project_json(client, headers, project_id)
    carousel = next(a for a in project["assets"] if a["key"] == "carousel")["content"]
    edited = await client.patch(f"/api/v1/projects/{project_id}/assets/carousel", json={"content": carousel}, headers=headers)
    assert edited.status_code == 200 and edited.json()["status"] == "In Review"

    assert (await client.get(f"/api/v1/approvals/review/{token}")).json()["items"] == []
    late = await client.post(f"/api/v1/approvals/review/{token}", json={"decisions": [{"project_id": project_id, "approved": True}]})
    assert late.status_code == 404
    assert (await _project_json(client, headers, project_id))["status"] == "In Review"


@pytest.mark.asyncio
async def test_a_newer_email_replaces_the_older_one(client: AsyncClient, db_session: AsyncSession):
    _, headers = await _doctor(client, db_session, "resend@example.com")
    project_id = await _project(client, headers, "Migraine")
    _, old, _ = await _send(client, headers, [project_id])
    _, new, _ = await _send(client, headers, [project_id])  # Awaiting Approval can be sent again

    assert (await client.get(f"/api/v1/approvals/review/{old}")).json()["items"] == []
    assert [i["decision"] for i in (await client.get(f"/api/v1/approvals/review/{new}")).json()["items"]] == ["pending"]


@pytest.mark.asyncio
async def test_the_doctor_can_skip_the_email_and_approve_in_the_app(client: AsyncClient, db_session: AsyncSession):
    body, headers = await _doctor(client, db_session, "skip@example.com")
    project_id = await _project(client, headers, "Back pain")
    _, token, _ = await _send(client, headers, [project_id])
    before = await _credits(db_session, body["doctor"]["id"])

    assert (await client.post(f"/api/v1/projects/{project_id}/review", json={"reviewed": True}, headers=headers)).status_code == 200
    approved = await client.post(f"/api/v1/projects/{project_id}/approve", headers=headers)
    assert approved.status_code == 200 and approved.json()["status"] == "Approved"
    assert await _credits(db_session, body["doctor"]["id"]) == before + 3

    # The email's ask is withdrawn: it can't approve (and charge) a second time.
    assert (await client.get(f"/api/v1/approvals/review/{token}")).json()["items"] == []
    late = await client.post(f"/api/v1/approvals/review/{token}", json={"decisions": [{"project_id": project_id, "approved": True}]})
    assert late.status_code == 404


@pytest.mark.asyncio
async def test_only_ready_content_in_review_can_be_sent(client: AsyncClient, db_session: AsyncSession):
    _, headers = await _doctor(client, db_session, "sendrules@example.com")
    draft = await _project(client, headers, "Draft one", generate=False)
    ready = await _project(client, headers, "Ready one")
    other = await register_doctor(client, email="someone-else@example.com")

    with patch("app.api.v1.endpoints.approvals.get_email_provider", return_value=Outbox()) as provider:
        refused = await client.post("/api/v1/approvals", json={"project_ids": [ready, draft]}, headers=headers)
        assert refused.status_code == 409 and "Draft one" in refused.json()["detail"]
        assert (await _project_json(client, headers, ready))["status"] == "In Review"  # all or nothing
        assert provider.return_value.sent == []
        stranger = await client.post("/api/v1/approvals", json={"project_ids": [ready]},
                                     headers=auth_headers(other["access_token"]))
        assert stranger.status_code == 404
        assert (await client.post("/api/v1/approvals", json={"project_ids": []}, headers=headers)).status_code == 422
        assert (await client.post("/api/v1/approvals", json={"project_ids": [ready]})).status_code == 401

    # Without an address, it goes to the account's own email.
    sent, _, outbox = await _send(client, headers, [ready])
    assert sent["sent_to"] == "sendrules@example.com" and outbox.sent[0]["to"] == "sendrules@example.com"
