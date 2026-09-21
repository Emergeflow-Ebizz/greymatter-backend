from datetime import date, timedelta

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.deps import CurrentDoctor, DbSession
from app.core.exceptions import PlanUpgradeRequiredError, QuotaExceededError
from app.models.enums import DayStatus, SpendAction
from app.models.weekly_plan import WeeklyPlan, WeeklyPlanDay
from app.schemas.weekly_plan import WeeklyPlanOut
from app.services.providers.content_generation.registry import get_content_generation_provider
from app.services.usage_service import spend

router = APIRouter(prefix="/weekly-plan", tags=["weekly-plan"])

_DAY_LABELS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _current_week_start() -> date:
    today = date.today()
    return today - timedelta(days=today.weekday())


async def _get_plan_with_days(db: DbSession, plan_id: int) -> WeeklyPlan:
    result = await db.execute(select(WeeklyPlan).options(selectinload(WeeklyPlan.days)).where(WeeklyPlan.id == plan_id))
    return result.scalar_one()


@router.get("", response_model=WeeklyPlanOut)
async def get_current_week(doctor: CurrentDoctor, db: DbSession) -> WeeklyPlanOut:
    week_start = _current_week_start()
    result = await db.execute(
        select(WeeklyPlan)
        .options(selectinload(WeeklyPlan.days))
        .where(WeeklyPlan.doctor_id == doctor.id, WeeklyPlan.week_start == week_start)
    )
    plan = result.scalar_one_or_none()
    if plan is None:
        provider = get_content_generation_provider()
        ideas = await provider.generate_ideas(doctor.specialization or "General practice", 7)
        plan = WeeklyPlan(doctor_id=doctor.id, week_start=week_start)
        db.add(plan)
        await db.flush()
        for i, idea in enumerate(ideas):
            db.add(WeeklyPlanDay(plan_id=plan.id, day_index=i, topic=idea["topic"], label=idea["label"]))
        await db.commit()
        plan = await _get_plan_with_days(db, plan.id)
    return WeeklyPlanOut.model_validate(plan)


@router.post("/days/{day_id}/accept", response_model=WeeklyPlanOut)
async def accept_day(day_id: int, doctor: CurrentDoctor, db: DbSession) -> WeeklyPlanOut:
    day = await _get_owned_day(db, doctor.id, day_id)
    day.status = DayStatus.ACCEPTED
    await db.commit()
    return await _get_current_week_out(db, doctor.id, day.plan_id)


@router.post("/days/{day_id}/regenerate", response_model=WeeklyPlanOut)
async def regenerate_day(day_id: int, doctor: CurrentDoctor, db: DbSession) -> WeeklyPlanOut:
    day = await _get_owned_day(db, doctor.id, day_id)
    try:
        await spend(db, doctor, SpendAction.IDEA_SUGGESTION, credits=2, reference=f"weekly_plan_day:{day_id}")
    except (QuotaExceededError, PlanUpgradeRequiredError) as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=exc.message) from exc

    provider = get_content_generation_provider()
    [idea] = await provider.generate_ideas(doctor.specialization or "General practice", 1)
    day.topic, day.label, day.status = idea["topic"], idea["label"], DayStatus.SUGGESTED
    await db.commit()
    return await _get_current_week_out(db, doctor.id, day.plan_id)


async def _get_owned_day(db: DbSession, doctor_id: int, day_id: int) -> WeeklyPlanDay:
    result = await db.execute(
        select(WeeklyPlanDay).join(WeeklyPlan).where(WeeklyPlanDay.id == day_id, WeeklyPlan.doctor_id == doctor_id)
    )
    day = result.scalar_one_or_none()
    if day is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Weekly plan day not found")
    return day


async def _get_current_week_out(db: DbSession, doctor_id: int, plan_id: int) -> WeeklyPlanOut:
    plan = await _get_plan_with_days(db, plan_id)
    return WeeklyPlanOut.model_validate(plan)
