from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

from app.schemas.doctor import DoctorProfile
from app.schemas.project import ProjectOut
from app.schemas.studio import StudioWorkspaceOut

MAX_APPROVAL_PROJECTS = 20


class ApprovalCreate(BaseModel):
    """Send one or more projects to the doctor for approval, in one email."""

    project_ids: list[int] = Field(min_length=1, max_length=MAX_APPROVAL_PROJECTS)
    email: EmailStr | None = None
    """Where to send it; the doctor's own sign-in email when left out."""
    message: str | None = Field(default=None, max_length=500)
    """A short note shown above the projects in the email and on the review page."""


class ApprovalCreatedOut(BaseModel):
    id: int
    project_ids: list[int]
    sent_to: str
    expires_at: datetime


class ApprovalItemOut(BaseModel):
    project: ProjectOut
    workspace: StudioWorkspaceOut | None = None
    """What the web Content Studio shows for the project (its slides, design and doctor
    lockup), so the review page draws it exactly; null when it has no carousel or post."""
    decision: Literal["pending", "approved", "changes_requested"]
    comment: str | None = None


class ApprovalReviewOut(BaseModel):
    """The public review page behind the emailed link."""

    doctor: DoctorProfile
    message: str | None = None
    expires_at: datetime
    items: list[ApprovalItemOut]


class ApprovalDecision(BaseModel):
    project_id: int
    approved: bool
    comment: str | None = Field(default=None, max_length=1000)
    """What to change, when not approved."""


class ApprovalDecisionsRequest(BaseModel):
    decisions: list[ApprovalDecision] = Field(min_length=1, max_length=MAX_APPROVAL_PROJECTS)
