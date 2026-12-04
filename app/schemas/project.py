import json
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_serializer, model_validator

from app.core.features import check_content_types_offered
from app.models.enums import AssetKey, AssetStatus, ContentType, ExportDestination, Language, ProjectStatus
from app.services.caption_keywords import without_stock_disclaimer
from app.services.content_safety import safety_flags
from app.services.providers.common import MAX_CAROUSEL_SLIDES, MAX_VIDEO_SECONDS, MIN_CAROUSEL_SLIDES, MIN_VIDEO_SECONDS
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
        # Before "All" absorbs the rest, so a switched-off type is named, not hidden in it.
        check_content_types_offered(chosen)
        if ContentType.ALL in chosen:
            chosen = [ContentType.ALL]
        self.content_types = chosen
        self.content_type = chosen[0] if len(chosen) == 1 else ContentType.ALL
        return self


class ProjectCreate(ContentChoice):
    # Limits match the database columns, checked before any AI call is made.
    name: str = Field(min_length=1, max_length=255)
    topic: str = Field(min_length=1, max_length=500)
    language: Language = Language.ENGLISH
    audience: str = Field(default="Patients (general)", max_length=255)
    tone: str = Field(default="Educational", max_length=100)
    template_id: int | None = None
    weekly_plan_day_id: int | None = None
    idea: ContentIdeaOut | None = None
    """The idea the doctor accepted on the create page; it becomes the content strategy.
    Without one (the mobile app), the strategy is written for the topic as before."""
    video_seconds: int | None = Field(default=None, ge=MIN_VIDEO_SECONDS, le=MAX_VIDEO_SECONDS)
    """How long the video script runs (Video script or All); kept only when there is one."""
    slide_count: int | None = Field(default=None, ge=MIN_CAROUSEL_SLIDES, le=MAX_CAROUSEL_SLIDES)
    """How many slides the carousel has, not counting the closing contact slide; kept only for
    a plain carousel (a designed template has its own four)."""
    draft_id: int | None = None
    """The draft saved while the doctor was on the create page: it becomes this project."""


DraftStep = Literal["details", "ideas"]
MAX_DRAFT_STATE_CHARS = 60_000


class ProjectDraftSave(BaseModel):
    """The create page as the doctor left it, saved as they go. Lenient (a half-filled form
    is fine): only what the projects list shows is checked."""

    step: DraftStep = "details"
    topic: str = Field(default="", max_length=500)
    content_types: list[ContentType] = Field(default_factory=list, max_length=len(ContentType))
    language: Language = Language.ENGLISH
    audience: str = Field(default="Patients (general)", max_length=255)
    tone: str = Field(default="Educational", max_length=100)
    state: dict = Field(default_factory=dict)
    """The page's own state to restore (form, ideas, the one picked, refine notes)."""

    @model_validator(mode="after")
    def _small_state(self) -> "ProjectDraftSave":
        # A draft becomes the project, so it can't hold a type a new project can't use.
        check_content_types_offered(self.content_types)
        if len(json.dumps(self.state, ensure_ascii=False)) > MAX_DRAFT_STATE_CHARS:
            raise ValueError("The draft is too large to save.")
        return self


class ProjectIdeasRequest(ContentChoice):
    """The create page's choices, before a project exists, plus Refine's description."""

    topic: str = Field(min_length=1, max_length=300)
    language: Language = Language.ENGLISH
    audience: str = Field(default="Patients (general)", max_length=255)
    tone: str = Field(default="Educational", max_length=100)
    template_id: int | None = None
    weekly_plan_day_id: int | None = None
    details: str = Field(default="", max_length=MAX_IDEA_DETAILS)
    """Refine: the doctor's own description of the idea they want."""
    previous: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list, max_length=20)
    """Titles of the ideas already shown, so a refined round doesn't repeat them."""
    count: int = Field(default=IDEA_COUNT, ge=1, le=IDEA_COUNT)
    """How many ideas to write. The web app asks for one at a time (the next only when the
    doctor moves on, with the earlier titles in `previous`); the mobile app gets all five."""


class ProjectIdeasOut(BaseModel):
    ideas: list[ContentIdeaOut]


class IdeaRefineRequest(ContentChoice):
    """Refine on one idea: the create page's choices, the idea, and the doctor's own
    description of what they want from it. Only that idea is rewritten."""

    topic: str = Field(min_length=1, max_length=300)
    language: Language = Language.ENGLISH
    audience: str = Field(default="Patients (general)", max_length=255)
    tone: str = Field(default="Educational", max_length=100)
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

    @computed_field
    @property
    def safety_flags(self) -> list[str]:
        """Medical claims the doctor should double-check while reviewing (app/services/content_safety.py)."""
        return safety_flags(self.content) if self.content else []

    @field_serializer("content")
    def _loadable_urls(self, content: dict | None) -> dict | None:
        """Generated images (post, images) as URLs the client can load: signed per read on a
        private S3 bucket, never stored. A copy, so the saved content is left alone."""
        if content and self.key == AssetKey.CAPTION and content.get("caption"):
            # A caption saved with the old stock disclaimer reads without it.
            return {**content, "caption": without_stock_disclaimer(content["caption"])}
        if not content or not isinstance(content.get("urls"), list):
            return content
        storage = get_storage_provider()
        return {**content, "urls": [storage.display_url_for(u) if isinstance(u, str) else u for u in content["urls"]]}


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
    slide_count: int | None = None
    status: ProjectStatus
    template_id: int | None = None
    template_layout: str | None = None
    """The designed template the carousel is drawn in (src/lib/carouselTemplates.js), if any."""
    strategy_text: str | None
    strategy_approved: bool
    reviewed: bool
    approval_comment: str | None = None
    """The doctor's change request from the email approval, until it is sent again."""
    approval_requested_at: datetime | None = None
    """When it was last sent to the doctor for approval by email."""
    approval_sent_to: str | None = None
    """Where the pending approval email went; null unless the project is Awaiting Approval."""
    draft_state: dict | None = None
    """The create page as the doctor left it, while the project is still being set up."""
    created_at: datetime
    updated_at: datetime
    assets: list[AssetOut] = []
    reference_images: list[ReferenceImageOut] = []

    @model_validator(mode="after")
    def _sent_to_only_while_waiting(self) -> "ProjectOut":
        if self.status != ProjectStatus.AWAITING_APPROVAL:
            self.approval_sent_to = None
        return self


class AssetStateOut(BaseModel):
    """An asset in the projects list: which one and whether it is ready, without its content."""

    model_config = ConfigDict(from_attributes=True)

    key: AssetKey
    status: AssetStatus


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
    draft_state: dict | None = Field(default=None, exclude=True)
    assets: list[AssetStateOut] = []
    """So the list can tell which In Review projects are ready to send for approval."""

    @computed_field
    @property
    def draft_step(self) -> str | None:
        """Where the doctor left the create page ("details" or "ideas"), else null."""
        return (self.draft_state or {}).get("step") if self.draft_state is not None else None


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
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
    destinations: list[ExportDestination] = Field(min_length=1, max_length=len(ExportDestination))
    """'instagram', 'facebook' or 'device'. The web project page sends one at a time, and
    settings.single_export_destination holds every client to that."""


class CarouselBackgroundRequest(BaseModel):
    """The project page's carousel background choice."""

    mode: Literal["image", "gradient", "restore", "template"]
    """"image": fresh AI backgrounds behind the slides; "gradient": no photos, the doctor's
    brand gradient instead; "restore": back to the pictures the slides had before the
    gradient (free, nothing is generated); "template": a designed template's own look again
    (free; its slide pictures never change with the background)."""
