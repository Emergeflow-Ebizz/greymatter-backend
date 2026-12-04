from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import PlanUpgradeRequiredError, QuotaExceededError
from app.models.doctor import Doctor
from app.models.enums import PlanTier, SpendAction
from app.models.plan import PlanDefinition
from app.models.usage import UsageLedgerEntry, UsageQuota

_TIER_RANK = {PlanTier.FREE: 0, PlanTier.PRO: 1, PlanTier.PREMIUM: 2}


_PERIOD = text("interval '1 month'")


async def get_or_create_quota(db: AsyncSession, doctor_id: int) -> UsageQuota:
    """The doctor's quota row for the current month. Created race-free (two first requests
    can't both insert it), and rolled over to a fresh month once a month has passed."""
    await db.execute(
        insert(UsageQuota)
        .values(doctor_id=doctor_id, period_start=func.now(), credits_used=0, images_used=0)
        .on_conflict_do_nothing(constraint="uq_usage_quota_doctor")
    )
    await db.execute(
        update(UsageQuota)
        .where(UsageQuota.doctor_id == doctor_id, UsageQuota.period_start <= func.now() - _PERIOD)
        .values(period_start=func.now(), credits_used=0, images_used=0)
        .execution_options(synchronize_session=False)
    )
    return (
        await db.execute(
            select(UsageQuota).where(UsageQuota.doctor_id == doctor_id).execution_options(populate_existing=True)
        )
    ).scalar_one()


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
    """Charges the doctor in one conditional UPDATE: the limit check and the new totals are a
    single statement, so requests at the same moment can't all pass the check or overwrite
    each other's totals. During the beta no limit applies, but use is still recorded."""
    if credits < 0 or images < 0:
        raise ValueError("spend amounts can't be negative")
    plan = await get_plan_definition(db, doctor.plan_tier)
    await get_or_create_quota(db, doctor.id)

    charge = (
        update(UsageQuota)
        .where(UsageQuota.doctor_id == doctor.id)
        .values(credits_used=UsageQuota.credits_used + credits, images_used=UsageQuota.images_used + images)
        .returning(UsageQuota.id)
        .execution_options(synchronize_session=False)
    )
    if not settings.beta_mode:
        charge = charge.where(
            UsageQuota.credits_used + credits <= plan.monthly_credits,
            UsageQuota.images_used + images <= plan.monthly_images,
        )
    if await db.scalar(charge) is None:
        quota = await get_or_create_quota(db, doctor.id)
        if quota.credits_used + credits > plan.monthly_credits:
            raise QuotaExceededError("Monthly credit limit reached - upgrade to continue.")
        raise QuotaExceededError("Monthly image limit reached - upgrade to continue.")

    db.add(UsageLedgerEntry(doctor_id=doctor.id, action=action, credits_spent=credits, images_spent=images, reference=reference))
    await db.flush()
    return (
        await db.execute(
            select(UsageQuota).where(UsageQuota.doctor_id == doctor.id).execution_options(populate_existing=True)
        )
    ).scalar_one()
