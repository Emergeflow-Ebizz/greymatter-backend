from fastapi import APIRouter
from sqlalchemy import select

from app.core.deps import CurrentDoctor, DbSession
from app.models.enums import PlanTier
from app.models.template import Template
from app.schemas.template import TemplateOut
from app.services.usage_service import get_plan_definition

router = APIRouter(prefix="/templates", tags=["templates"])


@router.get("", response_model=list[TemplateOut])
async def list_templates(doctor: CurrentDoctor, db: DbSession) -> list[TemplateOut]:
    plan = await get_plan_definition(db, doctor.plan_tier)
    unlocked_tiers = {PlanTier(t) for t in plan.unlocked_template_tiers.split(",")}

    result = await db.execute(select(Template))
    return [
        TemplateOut(
            id=t.id,
            name=t.name,
            category=t.category,
            required_tier=t.required_tier,
            description=t.description,
            unlocked=t.required_tier in unlocked_tiers,
        )
        for t in result.scalars().all()
    ]
