from sqlalchemy import JSON, Boolean, Enum, ForeignKey, String, Text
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
    language: Mapped[Language] = mapped_column(Enum(Language, name="language"), default=Language.ENGLISH)
    audience: Mapped[str] = mapped_column(String(255), default="Patients (general)")
    tone: Mapped[str] = mapped_column(String(100), default="Educational")
    status: Mapped[ProjectStatus] = mapped_column(Enum(ProjectStatus, name="project_status"), default=ProjectStatus.DRAFT)

    strategy_text: Mapped[str | None] = mapped_column(Text)
    strategy_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False)

    assets: Mapped[list["ContentAsset"]] = relationship(back_populates="project", cascade="all, delete-orphan")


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
