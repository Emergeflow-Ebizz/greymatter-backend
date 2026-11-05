from datetime import date, timedelta

from fastapi import APIRouter
from sqlalchemy import delete, func, select

from app.api.v1.endpoints import weekly_plan
from app.core.deps import CurrentDoctor, DbSession
from app.models.doctor import Doctor
from app.models.trending import TrendingTopic
from app.models.weekly_plan import WeeklyPlan, WeeklyPlanDay
from app.schemas.trending import TrendingTopicOut
from app.services.content_language import in_indic_script
from app.services.providers.common import NewsArticle
from app.services.providers.news.registry import get_news_provider
from app.services.locks import advisory_xact_lock

router = APIRouter(prefix="/trending", tags=["trending"])

TRENDING_COUNT = 5
# Namespace for the per-specialty advisory lock taken while a doctor's trends are found.
_TRENDING_LOCK = 7302


def _date_label(published_at: str) -> str:
    try:
        return date.fromisoformat(published_at[:10]).strftime("%b %d").replace(" 0", " ")
    except ValueError:
        return ""


async def _doctors_trends(db: DbSession, doctor_id: int, week_start: date) -> list[TrendingTopic]:
    result = await db.execute(
        select(TrendingTopic)
        .where(TrendingTopic.doctor_id == doctor_id, TrendingTopic.week_start == week_start)
        .order_by(TrendingTopic.rank)
    )
    topics = list(result.scalars().all())
    if any(in_indic_script(t.topic, t.description) for t in topics):
        # Trends are English only: a week found with non-English news is found again.
        await db.execute(delete(TrendingTopic).where(TrendingTopic.id.in_([t.id for t in topics])))
        await db.flush()
        return []
    return topics


async def _out(db: DbSession, doctor_id: int, week_start: date, topics: list[TrendingTopic]) -> list[TrendingTopicOut]:
    """The topics in rank order, the first one flagged hot, and each marked selected when
    a day of this doctor's current or next week plan was planned from it."""
    result = await db.execute(
        select(WeeklyPlanDay.trend_id)
        .join(WeeklyPlan, WeeklyPlan.id == WeeklyPlanDay.plan_id)
        .where(
            WeeklyPlan.doctor_id == doctor_id,
            WeeklyPlan.week_start.in_([week_start, week_start + timedelta(days=7)]),
            WeeklyPlanDay.trend_id.is_not(None),
        )
    )
    planned = set(result.scalars().all())
    out = []
    for index, topic in enumerate(topics):
        item = TrendingTopicOut.model_validate(topic)
        item.rank, item.hot, item.selected = index, index == 0, topic.id in planned
        out.append(item)
    return out


@router.get("", response_model=list[TrendingTopicOut])
async def list_trending(doctor: CurrentDoctor, db: DbSession) -> list[TrendingTopicOut]:
    """This week's trending topics for this doctor alone: real news in their specialty,
    found the first time they look each week (one news fetch) and kept for the week. No
    two doctors in the same specialty get the same article in a week."""
    week_start = weekly_plan._current_week_start()
    topics = await _doctors_trends(db, doctor.id, week_start)
    if topics:
        return await _out(db, doctor.id, week_start, topics)

    specialization = doctor.specialization or "General practice"
    # Doctors of one specialty are served one at a time, so each sees what the others got
    # (and an open dialog asked for twice fetches once). Released when the request ends.
    await advisory_xact_lock(
        db, _TRENDING_LOCK, func.hashtext(specialization.lower()), "Trending topics are still being found. Try again in a moment."
    )
    topics = await _doctors_trends(db, doctor.id, week_start)
    if topics:
        return await _out(db, doctor.id, week_start, topics)

    result = await db.execute(
        select(TrendingTopic)
        .join(Doctor, Doctor.id == TrendingTopic.doctor_id)
        .where(
            TrendingTopic.week_start == week_start,
            func.lower(TrendingTopic.specialization) == specialization.lower(),
            TrendingTopic.doctor_id != doctor.id,
        )
        .order_by(TrendingTopic.id)
    )
    taken = [
        NewsArticle(title=t.topic, description=t.description or "", source=t.source_name or "", url=t.source_url or "",
                    published_at=t.published_at or "")
        for t in result.scalars().all()
    ]
    taken_urls = {a.url for a in taken if a.url}
    taken_titles = {a.title.strip().lower() for a in taken}

    articles = await get_news_provider().fetch_health_topics(specialization, count=TRENDING_COUNT, exclude=taken)
    fresh: list[NewsArticle] = []
    for article in articles:
        title = article.title.strip().lower()
        if article.url in taken_urls or title in taken_titles or title in {a.title.strip().lower() for a in fresh}:
            continue  # a colleague already has it (or it's a repeat): never show it twice
        if in_indic_script(article.title, article.description):
            continue  # trends are English only
        fresh.append(article)

    for rank, article in enumerate(fresh[:TRENDING_COUNT]):
        db.add(TrendingTopic(
            doctor_id=doctor.id, week_start=week_start, specialization=specialization, rank=rank,
            topic=article.title[:255], genre=(article.source or "News")[:100], growth=_date_label(article.published_at),
            description=article.description or None, source_url=article.url[:1000] or None,
            source_name=article.source[:255] or None, published_at=article.published_at[:64] or None,
        ))
    await db.commit()
    return await _out(db, doctor.id, week_start, await _doctors_trends(db, doctor.id, week_start))
