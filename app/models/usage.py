from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.models.enums import SpendAction
from app.models.mixins import TimestampMixin


class UsageQuota(TimestampMixin, Base):
    """Running totals for the doctor's current billing period. One row per doctor."""

    __tablename__ = "usage_quotas"
    __table_args__ = (UniqueConstraint("doctor_id", name="uq_usage_quota_doctor"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"))
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    credits_used: Mapped[int] = mapped_column(Integer, default=0)
    images_used: Mapped[int] = mapped_column(Integer, default=0)

    doctor: Mapped["Doctor"] = relationship()  # noqa: F821


class UsageLedgerEntry(Base):
    """Append-only log of every credit/image spend, for history and usage-warning derivation."""

    __tablename__ = "usage_ledger_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), index=True)
    action: Mapped[SpendAction] = mapped_column(Enum(SpendAction, name="spend_action"))
    credits_spent: Mapped[int] = mapped_column(Integer, default=0)
    images_spent: Mapped[int] = mapped_column(Integer, default=0)
    reference: Mapped[str | None] = mapped_column(String(255))
    """Free-form reference, e.g. 'project:42' or 'weekly_plan_day:7'."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
