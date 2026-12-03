import logging

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from app.core.config import settings
from app.core.deps import CurrentDoctor, DbSession
from app.models.admin_shared import PlanSettings
from app.models.enums import PlanTier
from app.models.plan import PlanDefinition
from app.schemas.plan import CheckoutRequest, CheckoutResponse, PlanOut, UsageOut
from app.services.providers.payment.registry import get_payment_provider
from app.services.usage_service import get_or_create_quota, get_plan_definition

logger = logging.getLogger(__name__)
router = APIRouter(tags=["plans"])

BETA_PLANS_MESSAGE = "Plans and billing are disabled for beta testers. Every feature is open during the beta."


def _to_plan_out(plan: PlanDefinition, extra: PlanSettings | None = None) -> PlanOut:
    return PlanOut(
        tier=plan.tier,
        monthly_credits=plan.monthly_credits,
        monthly_images=plan.monthly_images,
        storage_gb=plan.storage_gb,
        price_inr=float(plan.price_inr),
        unlocked_template_tiers=[PlanTier(t) for t in plan.unlocked_template_tiers.split(",")],
        display_name=extra.display_name if extra else None,
        features=[str(f) for f in (extra.features or [])] if extra else [],
        available=extra.is_available if extra else True,
    )


async def _admin_plan_settings(db: DbSession) -> dict[str, PlanSettings]:
    """The admin panel's settings per tier. Empty (every plan offered, no extra features)
    where the admin's table doesn't exist, e.g. a database the admin service hasn't
    migrated: the savepoint keeps that failure from spoiling the rest of the request."""
    try:
        async with db.begin_nested():
            rows = (await db.execute(select(PlanSettings))).scalars().all()
    except DBAPIError:
        logger.warning("Couldn't read the admin's plan settings; showing every plan", exc_info=True)
        return {}
    return {row.tier: row for row in rows}


@router.get("/plans", response_model=list[PlanOut])
async def list_plans(db: DbSession) -> list[PlanOut]:
    result = await db.execute(select(PlanDefinition))
    extras = await _admin_plan_settings(db)
    return [_to_plan_out(p, extras.get(p.tier.value)) for p in result.scalars().all()]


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
    extra = (await _admin_plan_settings(db)).get(body.target_tier.value)
    if extra is not None and not extra.is_available and doctor.plan_tier != body.target_tier:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This plan isn't available right now. Choose another plan.")
    provider = get_payment_provider()
    session = await provider.create_checkout_session(doctor.id, body.target_tier.value)
    if session.get("status") == "approved":
        doctor.plan_tier = body.target_tier
        await db.commit()
    return CheckoutResponse(checkout_url=session.get("checkout_url"), status=session.get("status", "pending"))
