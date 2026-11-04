"""Doctor approval by email link: shared by the /approvals routes and by every edit that
reopens a project's review (an edited project can't be approved from an older email)."""

import hashlib
import secrets
from collections.abc import Collection
from datetime import datetime, timezone

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.approval import PENDING, ApprovalItem
from app.models.enums import ProjectStatus
from app.models.project import ContentProject

# What an edit reopens: approved or exported content, or content waiting on the doctor.
_REOPENED = (ProjectStatus.AWAITING_APPROVAL, ProjectStatus.APPROVED, ProjectStatus.EXPORTED)


def new_token() -> tuple[str, str]:
    """(token for the link, its SHA-256 to store)."""
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def void_pending(db: AsyncSession, project_ids: Collection[int]) -> None:
    """Withdraws the projects' undecided approval asks, so an older email can't approve them."""
    if not project_ids:
        return
    await db.execute(
        update(ApprovalItem)
        .where(
            ApprovalItem.project_id.in_(list(project_ids)),
            ApprovalItem.decision == PENDING,
            ApprovalItem.voided_at.is_(None),
        )
        .values(voided_at=datetime.now(timezone.utc))
    )


async def reopen_review(db: AsyncSession, project: ContentProject) -> None:
    """An edit or regeneration of approved, exported or awaiting content: it goes back to In
    Review, to be reviewed again, and any email asking the doctor to approve it is void."""
    if project.status not in _REOPENED:
        return
    if project.status == ProjectStatus.AWAITING_APPROVAL:
        await void_pending(db, [project.id])
    project.status = ProjectStatus.IN_REVIEW
    project.reviewed = False
