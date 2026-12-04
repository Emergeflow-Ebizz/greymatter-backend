from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, model_validator

from app.models.enums import ContentType, Language, ProjectStatus
from app.schemas.doctor import PublicDoctorProfile
from app.schemas.studio import StudioDesign, StudioImageOut, StudioWorkspaceOut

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


class PublicProjectOut(BaseModel):
    """A project as the public review page sees it: what it is and its content. Never its
    draft, strategy, reference images (clinical scans), or who the approval went to."""

    id: int
    name: str
    topic: str
    content_type: ContentType
    content_types: list[ContentType] = []
    language: Language
    status: ProjectStatus
    template_id: int | None = None
    template_layout: str | None = None
    assets: list[dict] = []


class PublicBrandSettings(BaseModel):
    brand_preferences: dict = {}


class PublicWorkspaceOut(BaseModel):
    """The parts of the Content Studio workspace the review page draws with."""

    doctor: PublicDoctorProfile
    settings: PublicBrandSettings
    design: StudioDesign
    template_layout: str | None = None
    background_images: list[StudioImageOut] = []

    @classmethod
    def from_workspace(cls, workspace: StudioWorkspaceOut, doctor: PublicDoctorProfile) -> "PublicWorkspaceOut":
        return cls(
            doctor=doctor,
            settings=PublicBrandSettings(brand_preferences=workspace.settings.brand_preferences or {}),
            design=workspace.design,
            template_layout=workspace.template_layout,
            background_images=workspace.background_images,
        )


class ApprovalItemOut(BaseModel):
    project: PublicProjectOut
    workspace: PublicWorkspaceOut | None = None
    """What the web Content Studio shows for the project (its slides, design and doctor
    lockup), so the review page draws it exactly; null when it has no carousel or post."""
    decision: Literal["pending", "approved", "changes_requested"]
    comment: str | None = None


class ApprovalReviewOut(BaseModel):
    """The public review page behind the emailed link."""

    doctor: PublicDoctorProfile
    message: str | None = None
    expires_at: datetime
    items: list[ApprovalItemOut]


class ApprovalDecision(BaseModel):
    project_id: int
    approved: bool
    comment: str | None = Field(default=None, max_length=1000)
    """What to change, when not approved."""

    @model_validator(mode="after")
    def _changes_say_what(self) -> "ApprovalDecision":
        # The review page asks for a comment before "Request changes" can be sent.
        if not self.approved and not (self.comment or "").strip():
            raise ValueError("Say what should change.")
        return self


class ApprovalDecisionsRequest(BaseModel):
    decisions: list[ApprovalDecision] = Field(min_length=1, max_length=MAX_APPROVAL_PROJECTS)
