from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from app.models.enums import AssetKey, AssetStatus, ContentType, Language, ProjectStatus
from app.services.providers.common import MAX_VIDEO_SECONDS, MIN_VIDEO_SECONDS
from app.services.providers.storage.registry import get_storage_provider


MAX_IDEA_DETAILS = 1000
IDEA_COUNT = 5


class ContentIdeaOut(BaseModel):
    """One idea on the create page: a working title, the opening line, and the plan."""

    title: str = Field(min_length=1, max_length=200)
    hook: str = Field(min_length=1, max_length=400)
    plan: str = Field(min_length=1, max_length=1200)


class ContentChoice(BaseModel):
    """The create page's content types: one (`content_type`, as the mobile app sends it) or
    several (`content_types`). "All" means everything. Afterwards `content_types` is the
    final list and `content_type` the project's one type ("All" when several are chosen)."""

    content_type: ContentType | None = None
    content_types: list[ContentType] = Field(default_factory=list, max_length=len(ContentType))

    @model_validator(mode="after")
    def _one_or_several(self) -> "ContentChoice":
        chosen = list(dict.fromkeys(self.content_types or ([self.content_type] if self.content_type else [])))
        if not chosen:
            raise ValueError("Choose at least one content type.")
        if ContentType.ALL in chosen:
            chosen = [ContentType.ALL]
        self.content_types = chosen
        self.content_type = chosen[0] if len(chosen) == 1 else ContentType.ALL
        return self


class ProjectCreate(ContentChoice):
    name: str
    topic: str
    language: Language = Language.ENGLISH
    audience: str = "Patients (general)"
    tone: str = "Educational"
    template_id: int | None = None
    weekly_plan_day_id: int | None = None
    idea: ContentIdeaOut | None = None
    """The idea the doctor accepted on the create page; it becomes the content strategy.
    Without one (the mobile app), the strategy is written for the topic as before."""
    video_seconds: int | None = Field(default=None, ge=MIN_VIDEO_SECONDS, le=MAX_VIDEO_SECONDS)
    """How long the video script runs (Video script or All); kept only when there is one."""


class ProjectIdeasRequest(ContentChoice):
    """The create page's choices, before a project exists, plus Refine's description."""

    topic: str = Field(min_length=1, max_length=300)
    language: Language = Language.ENGLISH
    audience: str = "Patients (general)"
    tone: str = "Educational"
    template_id: int | None = None
    weekly_plan_day_id: int | None = None
    details: str = Field(default="", max_length=MAX_IDEA_DETAILS)
    """Refine: the doctor's own description of the idea they want."""
    previous: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list, max_length=20)
    """Titles of the ideas already shown, so a refined round doesn't repeat them."""


class ProjectIdeasOut(BaseModel):
    ideas: list[ContentIdeaOut]


class IdeaRefineRequest(ContentChoice):
    """Refine on one idea: the create page's choices, the idea, and the doctor's own
    description of what they want from it. Only that idea is rewritten."""

    topic: str = Field(min_length=1, max_length=300)
    language: Language = Language.ENGLISH
    audience: str = "Patients (general)"
    tone: str = "Educational"
    template_id: int | None = None
    weekly_plan_day_id: int | None = None
    idea: ContentIdeaOut
    details: str = Field(min_length=1, max_length=MAX_IDEA_DETAILS)


class IdeaRefinedOut(BaseModel):
    idea: ContentIdeaOut


class AssetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    key: AssetKey
    status: AssetStatus
    content: dict | None
    file_url: str | None


class ReferenceImageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    content_type: str
    size_bytes: int
    original_filename: str | None
    created_at: datetime
    storage_key: str = Field(exclude=True)

    @computed_field
    @property
    def url(self) -> str:
        """A fresh displayable URL (presigned on S3) generated per read, never stored."""
        return get_storage_provider().get_display_url(self.storage_key)


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    topic: str
    content_type: ContentType
    content_types: list[ContentType] = []
    """Every content type the project makes (several can be chosen; else just content_type)."""
    language: Language
    audience: str
    tone: str
    video_seconds: int | None = None
    status: ProjectStatus
    template_id: int | None = None
    template_layout: str | None = None
    """The designed template the carousel is drawn in (src/lib/carouselTemplates.js), if any."""
    strategy_text: str | None
    strategy_approved: bool
    reviewed: bool
    created_at: datetime
    updated_at: datetime
    assets: list[AssetOut] = []
    reference_images: list[ReferenceImageOut] = []


class ProjectListOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    topic: str
    content_type: ContentType
    content_types: list[ContentType] = []
    language: Language
    status: ProjectStatus
    updated_at: datetime


class ProjectUpdate(BaseModel):
    name: str | None = None
    template_id: int | None = None


class AssetContentUpdate(BaseModel):
    content: dict
    """Replaces the asset's content wholesale - shape must match what that asset key
    already stores (e.g. {"slides": [...]} for a carousel, {"caption","hashtags"} for a
    caption). No AI call, no credit spend - this is the manual-edit path (the mobile
    "Edit content" screen and the web Content Studio both save through this)."""


class MarkReviewedRequest(BaseModel):
    reviewed: bool = True


class ExportRequest(BaseModel):
    destinations: list[str]
    """Values from ExportDestination: 'instagram', 'facebook', 'device'."""


class CarouselBackgroundRequest(BaseModel):
    """The project page's carousel background choice."""

    mode: Literal["image", "gradient", "restore", "template"]
    """"image": fresh AI backgrounds behind the slides; "gradient": no photos, the doctor's
    brand gradient instead; "restore": back to the pictures the slides had before the
    gradient (free, nothing is generated); "template": a designed template's own look again
    (free; its slide pictures never change with the background)."""
