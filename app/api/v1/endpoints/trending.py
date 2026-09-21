from fastapi import APIRouter
from sqlalchemy import select

from app.core.deps import CurrentDoctor, DbSession
from app.models.trending import TrendingTopic
from app.schemas.trending import TrendingTopicOut

router = APIRouter(prefix="/trending", tags=["trending"])


@router.get("", response_model=list[TrendingTopicOut])
async def list_trending(doctor: CurrentDoctor, db: DbSession) -> list[TrendingTopicOut]:
    result = await db.execute(select(TrendingTopic))
    return [TrendingTopicOut.model_validate(t) for t in result.scalars().all()]
