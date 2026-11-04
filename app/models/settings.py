from sqlalchemy import JSON, Boolean, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.models.mixins import TimestampMixin


DEFAULT_BRAND_PREFERENCES = {"palette": "Navy / teal", "typeface": "Sora + Manrope", "watermark_position": "br"}


class DoctorSettings(TimestampMixin, Base):
    """Preference groups shown on the Settings screens. Loosely-structured groups live in JSON;
    fields that are actually queried/enforced (theme, watermark) stay typed if ever needed."""

    __tablename__ = "doctor_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), unique=True)

    preferred_languages: Mapped[list[str]] = mapped_column(JSON, default=lambda: ["English"])
    # The language last picked on the create page: the next create page starts on it, and
    # weekly-plan and trending ideas are written in it.
    default_language: Mapped[str] = mapped_column(String(20), default="English", server_default="English")

    default_content_type: Mapped[str] = mapped_column(String(50), default="Carousel")
    default_tone: Mapped[str] = mapped_column(String(50), default="Educational")
    always_append_citations: Mapped[bool] = mapped_column(Boolean, default=True)
    disclaimer_text: Mapped[str] = mapped_column(String(500), default="Educational only")

    brand_preferences: Mapped[dict] = mapped_column(
        JSON,
        default=lambda: dict(DEFAULT_BRAND_PREFERENCES),
    )

    app_preferences: Mapped[dict] = mapped_column(
        JSON,
        default=lambda: {
            "theme": "light",
            "large_text": False,
            "autoplay_video": "wifi_only",
            "offline_drafts": True,
        },
    )

    doctor: Mapped["Doctor"] = relationship(back_populates="settings")  # noqa: F821
