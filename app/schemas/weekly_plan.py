from datetime import date

from pydantic import BaseModel, ConfigDict

from app.models.enums import DayStatus


class WeeklyPlanDayOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    day_index: int
    topic: str
    label: str
    status: DayStatus
    project_id: int | None


class WeeklyPlanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    week_start: date
    days: list[WeeklyPlanDayOut]
