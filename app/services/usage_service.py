from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import PlanUpgradeRequiredError, QuotaExceededError
from app.models.doctor import Doctor
from app.models.enums import PlanTier, SpendAction
from app.models.plan import PlanDefinition
from app.models.usage import UsageLedgerEntry, UsageQuota

_TIER_RANK = {PlanTier.FREE: 0, PlanTier.PRO: 1, PlanTier.PREMIUM: 2}


async def get_or_create_quota(db: AsyncSession, doctor_id: int) -> UsageQuota:
    result = await db.execute(select(UsageQuota).where(UsageQuota.doctor_id == doctor_id))
    quota = result.scalar_one_or_none()
    if quota is None:
        quota = UsageQuota(doctor_id=doctor_id, period_start=datetime.now(timezone.utc), credits_used=0, images_used=0)
        db.add(quota)
        await db.flush()
    return quota


async def get_plan_definition(db: AsyncSession, tier: PlanTier) -> PlanDefinition:
    result = await db.execute(select(PlanDefinition).where(PlanDefinition.tier == tier))
    plan = result.scalar_one_or_none()
    if plan is None:
        raise ValueError(f"Plan definition missing for tier {tier}. Run the seed script.")
    return plan


def plan_allows(doctor: Doctor, tier: PlanTier) -> bool:
    """Whether the doctor's plan includes a feature of `tier` (always, during the beta)."""
    return settings.beta_mode or _TIER_RANK[doctor.plan_tier] >= _TIER_RANK[tier]


def require_tier(doctor: Doctor, required_tier: PlanTier, feature_name: str) -> None:
    if not plan_allows(doctor, required_tier):
        raise PlanUpgradeRequiredError(
            f"'{feature_name}' needs a {required_tier.value} plan.", required_tier=required_tier.value
        )


async def spend(
    db: AsyncSession,
    doctor: Doctor,
    action: SpendAction,
    credits: int = 0,
    images: int = 0,
    reference: str | None = None,
) -> UsageQuota:
    plan = await get_plan_definition(db, doctor.plan_tier)
    quota = await get_or_create_quota(db, doctor.id)

    if settings.beta_mode:
        pass  # no limits during the beta; what was used is still recorded below
    elif quota.credits_used + credits > plan.monthly_credits:
        raise QuotaExceededError("Monthly credit limit reached - upgrade to continue.")
    elif quota.images_used + images > plan.monthly_images:
        raise QuotaExceededError("Monthly image limit reached - upgrade to continue.")

    quota.credits_used += credits
    quota.images_used += images
    db.add(UsageLedgerEntry(doctor_id=doctor.id, action=action, credits_spent=credits, images_spent=images, reference=reference))
    await db.flush()
    return quota
