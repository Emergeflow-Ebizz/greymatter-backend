from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Enum, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.models.enums import AssetKey, AssetStatus, ContentType, Language, ProjectStatus
from app.models.mixins import TimestampMixin


class ContentProject(TimestampMixin, Base):
    __tablename__ = "content_projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), index=True)
    template_id: Mapped[int | None] = mapped_column(ForeignKey("templates.id", ondelete="SET NULL"))
    weekly_plan_day_id: Mapped[int | None] = mapped_column(
        ForeignKey("weekly_plan_days.id", ondelete="SET NULL", use_alter=True, name="fk_content_projects_weekly_plan_day_id")
    )
    """use_alter breaks the create-order cycle with weekly_plan_days.project_id (added via a deferred ALTER TABLE)."""

    name: Mapped[str] = mapped_column(String(255))
    topic: Mapped[str] = mapped_column(String(500))
    content_type: Mapped[ContentType] = mapped_column(Enum(ContentType, name="content_type"))
    """The one type chosen, or "All" for several (see chosen_content_types)."""
    chosen_content_types: Mapped[list | None] = mapped_column("content_types", JSON)
    """The content types picked when there were several (their values), else None."""
    language: Mapped[Language] = mapped_column(Enum(Language, name="language"), default=Language.ENGLISH)
    audience: Mapped[str] = mapped_column(String(255), default="Patients (general)")
    tone: Mapped[str] = mapped_column(String(100), default="Educational")
    video_seconds: Mapped[int | None] = mapped_column(Integer)
    slide_count: Mapped[int | None] = mapped_column(Integer)
    """How many slides the plain carousel is written with, as the doctor chose on the create
    page (the closing contact slide isn't counted); None means DEFAULT_CAROUSEL_SLIDES."""
    """How long the video script runs, as the doctor chose on the create page; None (no
    video script, or a project from before the choice) means DEFAULT_VIDEO_SECONDS."""
    status: Mapped[ProjectStatus] = mapped_column(Enum(ProjectStatus, name="project_status"), default=ProjectStatus.DRAFT)

    strategy_text: Mapped[str | None] = mapped_column(Text)
    strategy_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False)
    approval_comment: Mapped[str | None] = mapped_column(Text)
    """What the doctor asked to change when they sent the email approval back (cleared when
    the project is sent for approval again)."""
    approval_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """When the project was last sent to the doctor for approval by email."""
    approval_sent_to: Mapped[str | None] = mapped_column(String(255))
    """The address that approval email went to."""
    draft_state: Mapped[dict | None] = mapped_column(JSON)
    """While the doctor is still on the create page: the step they reached ("details" or
    "ideas") and the page as they left it (their choices, the ideas shown, the one picked),
    so the project can be reopened there. Null once an idea is picked and the project is made."""
    design: Mapped[dict | None] = mapped_column(JSON)
    """Content Studio look, shared by every language: background, text colour, typeface and
    size, photo/logo corners (app/schemas/studio.py StudioDesign). Null = template default."""

    assets: Mapped[list["ContentAsset"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    reference_images: Mapped[list["ProjectReferenceImage"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="ProjectReferenceImage.id"
    )
    language_variants: Mapped[list["ProjectLanguageVariant"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="ProjectLanguageVariant.id"
    )
    studio_images: Mapped[list["ProjectStudioImage"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="ProjectStudioImage.id"
    )
    template: Mapped["Template | None"] = relationship(lazy="selectin")  # noqa: F821

    @property
    def content_types(self) -> list[ContentType]:
        """Every content type this project makes: the ones picked, or its one type."""
        if self.chosen_content_types:
            return [ContentType(v) for v in self.chosen_content_types]
        return [self.content_type]

    @property
    def template_layout(self) -> str | None:
        """The designed template the carousel is made in (carousel_templates.py), if any."""
        return self.template.layout if self.template is not None else None

    @property
    def template_design(self) -> list[str]:
        """The storage keys of the uploaded design the carousel is laid over, if any."""
        if self.template is None or self.template.layout:
            return []
        return list(self.template.design_pages or [])


class ContentAsset(Base):
    __tablename__ = "content_assets"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("content_projects.id", ondelete="CASCADE"), index=True)
    key: Mapped[AssetKey] = mapped_column(Enum(AssetKey, name="asset_key"))
    status: Mapped[AssetStatus] = mapped_column(Enum(AssetStatus, name="asset_status"), default=AssetStatus.GENERATING)
    content: Mapped[dict | None] = mapped_column("content_json", JSON)
    """Generated payload, shape depends on `key` (slide text, caption+hashtags, script beats, etc.)."""
    file_url: Mapped[str | None] = mapped_column(String(500))

    project: Mapped["ContentProject"] = relationship(back_populates="assets")


class ProjectReferenceImage(Base):
    """An image the doctor attached on Create (scan, chart, clinic photo) to guide the
    visuals. The bytes live in object storage under `storage_key`; they are read back and
    sent to the content model when the strategy is approved and assets are generated."""

    __tablename__ = "project_reference_images"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("content_projects.id", ondelete="CASCADE"), index=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), index=True)
    storage_key: Mapped[str] = mapped_column(String(500))
    """A bare storage key, never a URL - resolved to a displayable URL at read time."""
    content_type: Mapped[str] = mapped_column(String(50))
    size_bytes: Mapped[int] = mapped_column(Integer)
    original_filename: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    project: Mapped["ContentProject"] = relationship(back_populates="reference_images")


class ProjectLanguageVariant(TimestampMixin, Base):
    """A project's carousel and caption in another language (Content Studio "Language
    variants"). The project's own language lives in its assets; each other language the
    doctor generates gets one row here, edited independently. Design is shared."""

    __tablename__ = "project_language_variants"
    __table_args__ = (UniqueConstraint("project_id", "language", name="uq_project_language_variants_project_language"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("content_projects.id", ondelete="CASCADE"), index=True)
    language: Mapped[Language] = mapped_column(Enum(Language, name="language"))
    slides: Mapped[list] = mapped_column(JSON)
    """Same shape as the carousel asset's `slides`: [{heading, body, image_url?, layout?}]."""
    caption: Mapped[dict] = mapped_column(JSON)
    """{caption, hashtags} - same shape as the caption asset."""

    project: Mapped["ContentProject"] = relationship(back_populates="language_variants")


class ProjectStudioImage(Base):
    """A background image the doctor uploaded in the Content Studio. Slides point at it by
    id (`background_image.image_id` in the carousel/variant slides), so one upload can sit
    behind any number of slides in every language."""

    __tablename__ = "project_studio_images"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("content_projects.id", ondelete="CASCADE"), index=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), index=True)
    storage_key: Mapped[str] = mapped_column(String(500))
    """A bare storage key, never a URL - resolved to a displayable URL at read time."""
    content_type: Mapped[str] = mapped_column(String(50))
    size_bytes: Mapped[int] = mapped_column(Integer)
    original_filename: Mapped[str | None] = mapped_column(String(255))
    generated: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    """True for the AI background panoramas made with the carousel (not doctor uploads):
    replaced when the carousel is regenerated, and not counted against the upload limit."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    project: Mapped["ContentProject"] = relationship(back_populates="studio_images")
