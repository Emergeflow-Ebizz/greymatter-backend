from datetime import datetime, time

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Time, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(String(500))
    action_label: Mapped[str | None] = mapped_column(String(100))
    go_target: Mapped[str | None] = mapped_column(String(100))
    """Screen the notification deep-links to, e.g. 'preview', 'review', 'project', 'pricing'."""
    read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NotificationSettings(Base):
    __tablename__ = "notification_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), unique=True)

    push_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    email_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    in_app_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    email_digest_time: Mapped[time | None] = mapped_column(Time, default=None)

    notify_content_ready: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_approval_requests: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_usage_warnings: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_weekly_plan_digest: Mapped[bool] = mapped_column(Boolean, default=False)

    doctor: Mapped["Doctor"] = relationship(back_populates="notification_settings")  # noqa: F821
