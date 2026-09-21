from datetime import date

from sqlalchemy import Date, Enum, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.models.enums import DayStatus
from app.models.mixins import TimestampMixin


class WeeklyPlan(TimestampMixin, Base):
    __tablename__ = "weekly_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), index=True)
    week_start: Mapped[date] = mapped_column(Date)

    days: Mapped[list["WeeklyPlanDay"]] = relationship(
        back_populates="plan", cascade="all, delete-orphan", order_by="WeeklyPlanDay.day_index"
    )


class WeeklyPlanDay(Base):
    __tablename__ = "weekly_plan_days"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("weekly_plans.id", ondelete="CASCADE"))
    day_index: Mapped[int] = mapped_column(Integer)
    """0 = Monday .. 6 = Sunday."""
    topic: Mapped[str] = mapped_column(String(255))
    label: Mapped[str] = mapped_column(String(255))
    status: Mapped[DayStatus] = mapped_column(Enum(DayStatus, name="day_status"), default=DayStatus.SUGGESTED)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("content_projects.id", ondelete="SET NULL"))

    plan: Mapped["WeeklyPlan"] = relationship(back_populates="days")
