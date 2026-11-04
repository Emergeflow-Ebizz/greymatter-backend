from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.core.config import settings
from app.core.deps import CurrentDoctor, DbSession
from app.models.enums import PlanTier
from app.models.plan import PlanDefinition
from app.schemas.plan import CheckoutRequest, CheckoutResponse, PlanOut, UsageOut
from app.services.providers.payment.registry import get_payment_provider
from app.services.usage_service import get_or_create_quota, get_plan_definition

router = APIRouter(tags=["plans"])

BETA_PLANS_MESSAGE = "Plans and billing are disabled for beta testers. Every feature is open during the beta."


def _to_plan_out(plan: PlanDefinition) -> PlanOut:
    return PlanOut(
        tier=plan.tier,
        monthly_credits=plan.monthly_credits,
        monthly_images=plan.monthly_images,
        storage_gb=plan.storage_gb,
        price_inr=float(plan.price_inr),
        unlocked_template_tiers=[PlanTier(t) for t in plan.unlocked_template_tiers.split(",")],
    )


@router.get("/plans", response_model=list[PlanOut])
async def list_plans(db: DbSession) -> list[PlanOut]:
    result = await db.execute(select(PlanDefinition))
    return [_to_plan_out(p) for p in result.scalars().all()]


@router.get("/plans/usage", response_model=UsageOut)
async def get_usage(doctor: CurrentDoctor, db: DbSession) -> UsageOut:
    plan = await get_plan_definition(db, doctor.plan_tier)
    quota = await get_or_create_quota(db, doctor.id)
    return UsageOut(
        plan_tier=doctor.plan_tier,
        credits_used=quota.credits_used,
        credits_limit=plan.monthly_credits,
        images_used=quota.images_used,
        images_limit=plan.monthly_images,
        credits_percent=round(100 * quota.credits_used / plan.monthly_credits, 1) if plan.monthly_credits else 0,
        images_percent=round(100 * quota.images_used / plan.monthly_images, 1) if plan.monthly_images else 0,
        beta=settings.beta_mode,
    )


@router.post("/billing/checkout", response_model=CheckoutResponse)
async def checkout(body: CheckoutRequest, doctor: CurrentDoctor, db: DbSession) -> CheckoutResponse:
    if settings.beta_mode:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=BETA_PLANS_MESSAGE)
    provider = get_payment_provider()
    session = await provider.create_checkout_session(doctor.id, body.target_tier.value)
    if session.get("status") == "approved":
        doctor.plan_tier = body.target_tier
        await db.commit()
    return CheckoutResponse(checkout_url=session.get("checkout_url"), status=session.get("status", "pending"))
