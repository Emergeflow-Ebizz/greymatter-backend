"""Doctor approval by email link.

Whoever runs the account (the doctor, or staff on their login) sends one or more projects
that are In Review to the doctor in one email. The link opens a public review page on the
web app (the link's token is the only key, so the review routes take no sign-in), where the
doctor approves each project or asks for changes. Approving charges the same credits as
approving in the app; asking for changes puts the project back In Review with the comment
and a notification.

The doctor can also skip the email ("Skip, I'm the doctor"): POST /projects/{id}/review
then /approve works on a project that is Awaiting Approval, and withdraws the email's ask.
Any edit or regeneration of the project withdraws it too (app/services/approvals.py).
"""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.v1.endpoints.projects import _get_owned_project, approve_project, lock_project
from app.api.v1.endpoints.studio import _workspace
from app.core.config import settings
from app.core.deps import CurrentDoctor, DbSession
from app.core.rate_limit import ip_limit, limit
from app.models.approval import APPROVED, CHANGES_REQUESTED, PENDING, ApprovalItem, ApprovalRequest
from app.models.doctor import Doctor
from app.models.enums import AssetKey, AssetStatus, ProjectStatus
from app.models.notification import Notification, NotificationSettings
from app.models.project import ContentProject
from app.schemas.approval import (
    ApprovalCreate,
    ApprovalCreatedOut,
    ApprovalDecisionsRequest,
    ApprovalItemOut,
    ApprovalReviewOut,
    PublicProjectOut,
    PublicWorkspaceOut,
)
from app.schemas.doctor import PublicDoctorProfile
from app.schemas.project import ProjectOut
from app.services.approvals import hash_token, new_token, void_pending
from app.services.email_templates import approval_request_email
from app.services.providers.email.registry import get_email_provider

router = APIRouter(prefix="/approvals", tags=["approvals"])

APPROVAL_LINK_DAYS = 14
MAX_APPROVAL_EMAILS_PER_DAY = 20
MAX_OTHER_RECIPIENTS_PER_DAY = 5
# A project with one of these is shown on the review page as the studio draws it.
_DESIGNED_ASSETS = {AssetKey.CAROUSEL, AssetKey.POST}


def review_url(token: str) -> str:
    return f"{settings.web_app_url.rstrip('/')}/review/{token}"


@router.post("", response_model=ApprovalCreatedOut, status_code=status.HTTP_201_CREATED)
async def send_for_approval(body: ApprovalCreate, doctor: CurrentDoctor, db: DbSession) -> ApprovalCreatedOut:
    """Emails the doctor a link to approve these projects together. Each must be In Review
    (or Awaiting Approval, to send it again) with every asset ready. A project sent again
    leaves the older email's ask void, and its last change request is cleared."""
    project_ids = list(dict.fromkeys(body.project_ids))
    projects = [await _get_owned_project(db, doctor.id, project_id) for project_id in project_ids]
    for project in projects:
        if project.status not in (ProjectStatus.IN_REVIEW, ProjectStatus.AWAITING_APPROVAL):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f'"{project.name}" is {project.status.value}: only content in review can be sent for approval.',
            )
        if not project.assets or any(a.status != AssetStatus.READY for a in project.assets):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f'"{project.name}" isn\'t ready yet: generate all of its content before sending it for approval.',
            )

    sent_to = str(body.email or doctor.email).strip().lower()
    # One account can't turn this into a mailer: a daily cap on emails, and a smaller one on
    # addresses other than the doctor's own or the clinic reception's.
    await limit("approval-send", str(doctor.id), MAX_APPROVAL_EMAILS_PER_DAY, 86400,
                "You've sent the most approval emails allowed today. Please try again tomorrow.")
    own = {doctor.email.lower(), (doctor.reception_email or "").lower()}
    if sent_to not in own:
        await limit("approval-recipient", str(doctor.id), MAX_OTHER_RECIPIENTS_PER_DAY, 86400,
                    "You've sent approvals to the most new addresses allowed today. Send it to your own email, or try tomorrow.")

    await void_pending(db, project_ids)
    token, token_hash = new_token()
    now = datetime.now(timezone.utc)
    request = ApprovalRequest(
        doctor_id=doctor.id, token_hash=token_hash, sent_to=sent_to, message=(body.message or "").strip() or None,
        expires_at=now + timedelta(days=APPROVAL_LINK_DAYS),
        items=[ApprovalItem(project_id=project.id) for project in projects],
    )
    db.add(request)
    for project in projects:
        project.status = ProjectStatus.AWAITING_APPROVAL
        project.approval_comment = None
        project.approval_requested_at = now
        project.approval_sent_to = sent_to
    await db.flush()

    email = approval_request_email(
        doctor.name, [p.name for p in projects], review_url(token), APPROVAL_LINK_DAYS, request.message
    )
    # Sent before the commit: if the email can't go out, nothing is changed.
    await get_email_provider().send(sent_to, email.subject, email.text, email.html, email.images)
    await db.commit()
    return ApprovalCreatedOut(id=request.id, project_ids=project_ids, sent_to=sent_to, expires_at=request.expires_at)


async def _open(db: DbSession, token: str) -> tuple[ApprovalRequest, Doctor]:
    """The request behind a link: 404 for a link that never existed, 410 once it expired."""
    request = await db.scalar(
        select(ApprovalRequest)
        .options(selectinload(ApprovalRequest.items))
        .where(ApprovalRequest.token_hash == hash_token(token))
    )
    if request is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="This approval link isn't valid.")
    if request.expires_at <= datetime.now(timezone.utc):
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="This approval link has expired. Ask for the content to be sent for approval again.",
        )
    return request, await db.get(Doctor, request.doctor_id)


async def _review_out(db: DbSession, request: ApprovalRequest, doctor: Doctor) -> ApprovalReviewOut:
    items = []
    for item in request.items:
        if item.voided_at is not None:
            continue
        project = await _get_owned_project(db, doctor.id, item.project_id)
        designed = any(a.key in _DESIGNED_ASSETS for a in project.assets)
        workspace = await _workspace(db, doctor, project.id) if designed else None
        # Anyone with the link sees this page: only what draws the content, and only the
        # doctor's public details (app/schemas/approval.py).
        items.append(ApprovalItemOut(
            project=PublicProjectOut.model_validate(ProjectOut.model_validate(project).model_dump(mode="json")),
            workspace=PublicWorkspaceOut.from_workspace(workspace, PublicDoctorProfile.model_validate(doctor))
            if workspace is not None else None,
            decision=item.decision, comment=item.comment,
        ))
    return ApprovalReviewOut(
        doctor=PublicDoctorProfile.model_validate(doctor), message=request.message, expires_at=request.expires_at, items=items,
    )


@router.get("/review/{token}", response_model=ApprovalReviewOut, dependencies=[ip_limit("review-open", 120, 600)])
async def open_review(token: str, db: DbSession) -> ApprovalReviewOut:
    """Public (the link is the key): the projects in the email, each with its decision so far."""
    request, doctor = await _open(db, token)
    return await _review_out(db, request, doctor)


@router.post("/review/{token}", response_model=ApprovalReviewOut, dependencies=[ip_limit("review-decide", 30, 600)])
async def decide(token: str, body: ApprovalDecisionsRequest, db: DbSession) -> ApprovalReviewOut:
    """Public: the doctor's decisions, all applied or none. Approving works as approving in
    the app (same credits, same checks); asking for changes puts the project back In Review
    with the comment and tells the account in a notification. Each project is decided once,
    while it is still waiting on this email."""
    request, doctor = await _open(db, token)
    items = {item.project_id: item for item in request.items if item.voided_at is None}
    prefs = await db.scalar(select(NotificationSettings).where(NotificationSettings.doctor_id == doctor.id))
    now = datetime.now(timezone.utc)
    for decision in body.decisions:
        item = items.get(decision.project_id)
        if item is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="That content isn't part of this approval.")
        project: ContentProject = await _get_owned_project(db, doctor.id, item.project_id)
        await lock_project(db, project)
        await db.refresh(item, ["decision", "voided_at"])
        if item.voided_at is not None or item.decision != PENDING or project.status != ProjectStatus.AWAITING_APPROVAL:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=f'"{project.name}" has already been decided.'
            )
        item.decided_at = now
        if decision.approved:
            item.decision = APPROVED
            await db.flush()  # decided, so the approval below doesn't withdraw this item
            project.reviewed = True
            try:
                await approve_project(db, doctor, project)
            except HTTPException as exc:
                raise HTTPException(status_code=exc.status_code, detail=f'"{project.name}": {exc.detail}') from exc
        else:
            comment = (decision.comment or "").strip() or None
            item.decision, item.comment = CHANGES_REQUESTED, comment
            project.status = ProjectStatus.IN_REVIEW
            project.reviewed = False
            project.approval_comment = comment
            if prefs is None or (prefs.in_app_enabled and prefs.notify_approval_requests):
                db.add(Notification(
                    doctor_id=doctor.id, text=f"Changes requested on {project.name}"[:500], action_label="Open",
                    go_target="project", project_id=project.id,
                ))
    await db.commit()
    return await _review_out(db, request, doctor)
