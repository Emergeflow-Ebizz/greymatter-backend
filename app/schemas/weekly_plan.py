from datetime import date

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import DayStatus


class WeeklyPlanDayOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    day_index: int
    topic: str
    label: str
    status: DayStatus
    project_id: int | None
    source_title: str | None
    source_description: str | None
    source_url: str | None
    source_name: str | None
    source_published_at: str | None
    trend_id: int | None = None
    """Part of a trending topic's 7-day series."""


class WeeklyPlanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    week_start: date
    days: list[WeeklyPlanDayOut]


class PlannedDayOut(BaseModel):
    """One day of a trending topic's series, wherever it landed (this week or the next)."""

    id: int
    date: date
    week_start: date
    day_index: int
    topic: str
    label: str


class TrendingAddedOut(BaseModel):
    plan: WeeklyPlanOut
    """This week's plan, after the series was planned."""
    day_id: int
    """The series' first day."""
    already_planned: bool
    """True when this topic's series was already planned, so nothing changed."""
    planned: list[PlannedDayOut] = []
    """Every day of the series, in order (it can run into next week)."""
    next_week: WeeklyPlanOut | None = None
    """Next week's plan, when the series reaches into it."""


class MoveDayRequest(BaseModel):
    to_day_index: int = Field(ge=0, le=6)
    """0 = Monday .. 6 = Sunday. Whatever day currently sits there takes the moved day's old slot."""
