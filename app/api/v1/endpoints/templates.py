from fastapi import APIRouter
from sqlalchemy import select

from app.core.config import settings
from app.core.deps import CurrentDoctor, DbSession
from app.core.features import content_type_offered
from app.models.enums import PlanTier
from app.models.template import Template
from app.schemas.template import TemplateOut
from app.services.template_designs import design_urls
from app.services.usage_service import get_plan_definition

router = APIRouter(prefix="/templates", tags=["templates"])


@router.get("", response_model=list[TemplateOut])
async def list_templates(doctor: CurrentDoctor, db: DbSession) -> list[TemplateOut]:
    plan = await get_plan_definition(db, doctor.plan_tier)
    unlocked_tiers = {PlanTier(t) for t in plan.unlocked_template_tiers.split(",")}

    # Retired entries stay for the projects that used them, but aren't offered again.
    result = await db.execute(select(Template).where(Template.active.is_(True)).order_by(Template.id))
    return [
        TemplateOut(
            id=t.id,
            name=t.name,
            category=t.category,
            required_tier=t.required_tier,
            description=t.description,
            unlocked=settings.beta_mode or t.required_tier in unlocked_tiers,
            layout=t.layout,
            design_pages=[] if t.layout else design_urls(t),
        )
        for t in result.scalars().all()
        # Templates of a switched-off content type (app/core/features.py) aren't offered.
        if content_type_offered(t.category)
    ]
