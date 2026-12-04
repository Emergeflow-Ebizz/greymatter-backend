from datetime import date, timedelta

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.core.rate_limit import AI_GUARD
from app.core.deps import CurrentDoctor, DbSession
from app.core.exceptions import PlanUpgradeRequiredError, QuotaExceededError
from app.models.doctor import Doctor
from app.models.enums import DayStatus, Language, SpendAction
from app.models.trending import TrendingTopic
from app.models.weekly_plan import WeeklyPlan, WeeklyPlanDay
from app.schemas.weekly_plan import MoveDayRequest, PlannedDayOut, TrendingAddedOut, WeeklyPlanOut
from app.services.content_language import in_indic_script
from app.services.providers.content_generation.registry import get_content_generation_provider
from app.services.providers.news.registry import get_news_provider
from app.services.usage_service import spend
from app.services.locks import advisory_xact_lock

router = APIRouter(prefix="/weekly-plan", tags=["weekly-plan"])

_DAY_LABELS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _today() -> date:
    """Separate so tests can pin "today" - which day is next-open depends on it."""
    return date.today()


def _current_week_start() -> date:
    today = _today()
    return today - timedelta(days=today.weekday())


async def _get_plan_with_days(db: DbSession, plan_id: int) -> WeeklyPlan:
    # populate_existing: a move reorders days already loaded in this session, and the
    # relationship's day_index ordering is only applied when the collection is (re)loaded.
    result = await db.execute(
        select(WeeklyPlan)
        .options(selectinload(WeeklyPlan.days))
        .where(WeeklyPlan.id == plan_id)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one()


# Namespace for the per-doctor advisory lock taken while a week's plan is built.
_PLAN_BUILD_LOCK = 7301
_PLAN_BUSY = "Your week is still being prepared. Try again in a moment."


async def _find_plan(db: DbSession, doctor_id: int, week_start: date) -> WeeklyPlan | None:
    result = await db.execute(
        select(WeeklyPlan)
        .options(selectinload(WeeklyPlan.days))
        .where(WeeklyPlan.doctor_id == doctor_id, WeeklyPlan.week_start == week_start)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


def _not_english(plan: WeeklyPlan) -> list[WeeklyPlanDay]:
    """Days written in another language (plans used to follow the doctor's content
    language; they are English only now). A day whose project was started keeps its idea."""
    return [d for d in plan.days if d.project_id is None and in_indic_script(d.topic, d.label)]


async def _drop_not_english(db: DbSession, plan: WeeklyPlan) -> WeeklyPlan:
    """Removes the plan's non-English days, so they are filled again in English."""
    stale = _not_english(plan)
    for day in stale:
        await db.delete(day)
    if stale:
        await db.flush()
        plan = await _get_plan_with_days(db, plan.id)
    return plan


async def _get_or_build_current_plan(db: DbSession, doctor: Doctor) -> WeeklyPlan:
    week_start = _current_week_start()
    plan = await _find_plan(db, doctor.id, week_start)
    if plan is not None and len(plan.days) == len(_DAY_LABELS) and not _not_english(plan):
        return plan
    # A new doctor's first screens ask for the plan several times at once. Only one
    # request builds it (one paid news fetch); the others wait here, then read it. The
    # lock is released when the build commits or the request's transaction ends.
    await advisory_xact_lock(db, _PLAN_BUILD_LOCK, doctor.id, _PLAN_BUSY)
    plan = await _find_plan(db, doctor.id, week_start)
    if plan is not None:
        plan = await _drop_not_english(db, plan)
    if plan is None:
        plan = await _discover_and_build_plan(db, doctor, week_start)
    elif len(plan.days) < len(_DAY_LABELS):
        # Planned ahead with only some days (a trending series ran into this week):
        # the news fills the rest, and the series' days stay as they are.
        plan = await _discover_and_build_plan(db, doctor, week_start, plan=plan)
    return plan


@router.get("", response_model=WeeklyPlanOut)
async def get_current_week(doctor: CurrentDoctor, db: DbSession) -> WeeklyPlanOut:
    return WeeklyPlanOut.model_validate(await _get_or_build_current_plan(db, doctor))


SERIES_LENGTH = 7
SERIES_CREDITS = 2
# How far ahead a series may look for open days (weeks); in practice it needs one or two.
_SERIES_HORIZON_DAYS = 28


def _done(day: WeeklyPlanDay) -> bool:
    """A day that is settled: its content was started (a project), or its idea accepted."""
    return day.project_id is not None or day.status == DayStatus.ACCEPTED


async def _plan_for_week(db: DbSession, doctor: Doctor, week_start: date) -> WeeklyPlan:
    """A week's plan to put series days into: this week's (built as usual if missing), or a
    later week's as it stands, created empty if there is none yet (no news fetch: its other
    days are filled when that week comes round)."""
    if week_start == _current_week_start():
        return await _get_or_build_current_plan(db, doctor)
    plan = await _find_plan(db, doctor.id, week_start)
    if plan is None:
        plan = WeeklyPlan(doctor_id=doctor.id, week_start=week_start)
        db.add(plan)
        await db.flush()
        plan = await _get_plan_with_days(db, plan.id)
    return plan


def _planned(days: list[tuple[WeeklyPlan, WeeklyPlanDay]]) -> list[PlannedDayOut]:
    return [
        PlannedDayOut(id=day.id, date=plan.week_start + timedelta(days=day.day_index), week_start=plan.week_start,
                      day_index=day.day_index, topic=day.topic, label=day.label)
        for plan, day in days
    ]


@router.post("/trending/{trending_id}", response_model=TrendingAddedOut, dependencies=[AI_GUARD])
async def add_trending_topic(trending_id: int, doctor: CurrentDoctor, db: DbSession) -> TrendingAddedOut:
    """Plans a 7-day series on a trending topic: seven daily angles on the story (day 1
    explains the news itself), on the next seven open days from today. Days already done
    (content started, or the idea accepted) are kept and skipped, so with Monday to
    Wednesday done the series starts on Thursday and runs into next week. Every series day
    carries the story's article, so the content made from it explains that story.

    One content-model call (SERIES_CREDITS). Picking a topic whose series is already planned
    just reports where it is. The charge, the plan and the days are one transaction."""
    trending = await db.get(TrendingTopic, trending_id)
    if trending is None or trending.doctor_id != doctor.id:  # each doctor's trends are their own
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Trending topic not found")

    current = await _get_or_build_current_plan(db, doctor)  # commits a first-time build on its own
    # One plan change at a time for this doctor (a second click waits, then sees it planned).
    await advisory_xact_lock(db, _PLAN_BUILD_LOCK, doctor.id, _PLAN_BUSY)
    today = _today()

    # Walk forward from today, week by week: this topic's series if it's there already,
    # otherwise the first seven days that aren't done.
    plans: dict[date, WeeklyPlan] = {}
    existing: list[tuple[WeeklyPlan, WeeklyPlanDay]] = []
    slots: list[tuple[date, int, WeeklyPlanDay | None]] = []
    for offset in range(_SERIES_HORIZON_DAYS):
        when = today + timedelta(days=offset)
        week_start = when - timedelta(days=when.weekday())
        if week_start not in plans:
            plans[week_start] = (
                await _plan_for_week(db, doctor, week_start) if week_start == current.week_start
                else (await _find_plan(db, doctor.id, week_start))
            )
        plan = plans[week_start]
        day = next((d for d in plan.days if d.day_index == when.weekday()), None) if plan else None
        if day is not None and day.trend_id == trending.id:
            existing.append((plan, day))
        elif len(slots) < SERIES_LENGTH and (day is None or not _done(day)):
            slots.append((week_start, when.weekday(), day))
    if existing:
        first = existing[0][1]
        next_week = plans.get(current.week_start + timedelta(days=7))
        return TrendingAddedOut(
            plan=WeeklyPlanOut.model_validate(await _get_plan_with_days(db, current.id)), day_id=first.id,
            already_planned=True, planned=_planned(existing),
            next_week=WeeklyPlanOut.model_validate(next_week) if next_week and any(p is next_week for p, _ in existing) else None,
        )
    if len(slots) < SERIES_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="There aren't seven open days in the coming weeks. Start content from this topic in Create instead.",
        )

    try:
        await spend(db, doctor, SpendAction.IDEA_SUGGESTION, credits=SERIES_CREDITS, reference=f"trend:{trending.id}:series")
    except (QuotaExceededError, PlanUpgradeRequiredError) as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=exc.message) from exc
    series = await get_content_generation_provider().generate_topic_series(
        trending.topic, trending.description or "", doctor.specialization or "General practice", count=SERIES_LENGTH,
        language=Language.ENGLISH.value,
    )

    placed: list[tuple[WeeklyPlan, WeeklyPlanDay]] = []
    for (week_start, day_index, day), idea in zip(slots, series):
        if plans.get(week_start) is None:  # a later week with no plan yet: made now
            plans[week_start] = await _plan_for_week(db, doctor, week_start)
        plan = plans[week_start]
        if day is None:
            day = WeeklyPlanDay(plan_id=plan.id, day_index=day_index)
            db.add(day)
            plan.days.append(day)
        day.topic, day.label, day.status = idea["topic"], idea["label"] or "Trending", DayStatus.SUGGESTED
        day.source_title = trending.topic
        day.source_description = trending.description
        day.source_name = trending.source_name
        day.source_url = trending.source_url
        day.source_published_at = trending.published_at
        day.trend_id = trending.id
        day.project_id = None
        placed.append((plan, day))
    await db.commit()

    next_start = current.week_start + timedelta(days=7)
    next_week = await _find_plan(db, doctor.id, next_start) if any(p.week_start == next_start for p, _ in placed) else None
    return TrendingAddedOut(
        plan=WeeklyPlanOut.model_validate(await _get_plan_with_days(db, current.id)), day_id=placed[0][1].id,
        already_planned=False, planned=_planned(placed),
        next_week=WeeklyPlanOut.model_validate(next_week) if next_week else None,
    )


@router.get("/next", response_model=WeeklyPlanOut | None)
async def get_next_week(doctor: CurrentDoctor, db: DbSession) -> WeeklyPlanOut | None:
    """Next week's plan as it stands (the days a trending series put there), or null. Never
    fetches news: next week is filled when it comes round."""
    plan = await _find_plan(db, doctor.id, _current_week_start() + timedelta(days=7))
    if plan is not None and _not_english(plan):
        plan = await _drop_not_english(db, plan)
        await db.commit()
    return WeeklyPlanOut.model_validate(plan) if plan and plan.days else None


async def _discover_and_build_plan(
    db: DbSession, doctor: Doctor, week_start: date, plan: WeeklyPlan | None = None
) -> WeeklyPlan:
    """Discover -> 10 topics -> 7-day plan: exactly one news-provider fetch and one
    content-generation call, regardless of day_count. Given a plan that already holds some
    days, only its empty days are filled."""
    specialization = doctor.specialization or "General practice"

    news_provider = get_news_provider()
    articles = await news_provider.fetch_health_topics(specialization, count=10)

    content_provider = get_content_generation_provider()
    assignments = await content_provider.generate_weekly_plan(
        articles, specialization, day_count=len(_DAY_LABELS), language=Language.ENGLISH.value
    )

    if plan is None:
        plan = WeeklyPlan(doctor_id=doctor.id, week_start=week_start)
        db.add(plan)
        await db.flush()
        taken: set[int] = set()
    else:
        taken = {d.day_index for d in plan.days}  # loaded with the plan (_find_plan)
    # The plan's suggestions in day order, moved onto the days still empty.
    free = [i for i in range(len(_DAY_LABELS)) if i not in taken]
    for day_index, assignment in zip(free, sorted(assignments, key=lambda a: a.day_index)):
        article = articles[assignment.source_index]
        db.add(
            WeeklyPlanDay(
                plan_id=plan.id,
                day_index=day_index,
                topic=assignment.topic or article.title,
                label=assignment.label,
                source_title=article.title,
                source_description=article.description,
                source_url=article.url,
                source_name=article.source,
                source_published_at=article.published_at,
            )
        )
    await db.commit()
    return await _get_plan_with_days(db, plan.id)


@router.post("/days/{day_id}/accept", response_model=WeeklyPlanOut)
async def accept_day(day_id: int, doctor: CurrentDoctor, db: DbSession) -> WeeklyPlanOut:
    day = await _get_owned_day(db, doctor.id, day_id)
    day.status = DayStatus.ACCEPTED
    await db.commit()
    return await _get_current_week_out(db, doctor.id, day.plan_id)


@router.post("/days/{day_id}/regenerate", response_model=WeeklyPlanOut, dependencies=[AI_GUARD])
async def regenerate_day(day_id: int, doctor: CurrentDoctor, db: DbSession) -> WeeklyPlanOut:
    day = await _get_owned_day(db, doctor.id, day_id)
    try:
        await spend(db, doctor, SpendAction.IDEA_SUGGESTION, credits=2, reference=f"weekly_plan_day:{day_id}")
    except (QuotaExceededError, PlanUpgradeRequiredError) as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=exc.message) from exc

    provider = get_content_generation_provider()
    [idea] = await provider.generate_ideas(
        doctor.specialization or "General practice", 1, language=Language.ENGLISH.value
    )
    day.topic, day.label, day.status = idea["topic"], idea["label"], DayStatus.SUGGESTED
    # The new idea has no source article, and any project belonged to the old idea - leave
    # neither attached, or clients show the old article under the new topic and a project
    # created for the new idea can never link back to this day.
    day.source_title = day.source_description = day.source_url = day.source_name = None
    day.source_published_at = None
    day.project_id = None
    # Nor is it part of a trending series any more.
    day.trend_id = None
    await db.commit()
    return await _get_current_week_out(db, doctor.id, day.plan_id)


@router.post("/days/{day_id}/move", response_model=WeeklyPlanOut)
async def move_day(day_id: int, body: MoveDayRequest, doctor: CurrentDoctor, db: DbSession) -> WeeklyPlanOut:
    """Moves a day to another weekday, swapping it with whichever day is there. Status,
    topic and any linked project travel with the day; nothing is regenerated or charged."""
    day = await _get_owned_day(db, doctor.id, day_id)
    if body.to_day_index != day.day_index:
        result = await db.execute(
            select(WeeklyPlanDay).where(WeeklyPlanDay.plan_id == day.plan_id, WeeklyPlanDay.day_index == body.to_day_index)
        )
        other = result.scalar_one_or_none()
        if other is not None:
            other.day_index = day.day_index
        day.day_index = body.to_day_index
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
