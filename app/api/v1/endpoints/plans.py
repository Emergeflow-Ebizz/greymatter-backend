import logging

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError

from app.core.config import settings
from app.core.deps import CurrentDoctor, DbSession
from app.models.admin_shared import PlanSettings
from app.models.billing import PaymentWebhookEvent
from app.models.doctor import Doctor
from app.models.enums import PlanTier
from app.models.plan import PlanDefinition
from app.schemas.plan import CheckoutRequest, CheckoutResponse, PlanOut, UsageOut
from app.services.providers.payment.base import PaymentsUnavailableError, WebhookVerificationError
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
    """Starts a checkout at the payment provider. The plan changes only when the provider's
    signed webhook confirms the payment (POST /billing/webhook), never from this request;
    the one exception is the mock provider, which exists in development only."""
    if settings.beta_mode:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=BETA_PLANS_MESSAGE)
    extra = (await _admin_plan_settings(db)).get(body.target_tier.value)
    if extra is not None and not extra.is_available and doctor.plan_tier != body.target_tier:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This plan isn't available right now. Choose another plan.")
    provider = get_payment_provider()
    if provider.name == "mock" and not settings.is_development:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Payments aren't available yet.")
    try:
        session = await provider.create_checkout_session(doctor.id, body.target_tier.value)
    except PaymentsUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    if provider.name == "mock" and session.get("status") == "approved":
        doctor.plan_tier = body.target_tier
        await db.commit()
    return CheckoutResponse(checkout_url=session.get("checkout_url"), status=session.get("status", "pending"))


@router.post("/billing/webhook", status_code=status.HTTP_200_OK)
async def payment_webhook(request: Request, db: DbSession) -> dict[str, str]:
    """The payment provider's server-to-server notice. Verified on the raw body (signature and
    timestamp, by the provider adapter), recorded once per event id, and applied only when the
    amount and currency match the plan's price. Replays and retries answer 200 and change nothing."""
    provider = get_payment_provider()
    payload = await request.body()
    try:
        event = await provider.verify_webhook(payload, request.headers.get(provider.signature_header))
    except WebhookVerificationError as exc:
        logger.warning("Payment webhook refused (%s): %s", provider.name, exc)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Webhook not verified") from exc

    outcome = "ignored"
    doctor = await db.get(Doctor, event.doctor_id) if event.doctor_id else None
    try:
        tier = PlanTier(event.target_tier) if event.target_tier else None
    except ValueError:
        tier = None
    if event.event_type == "payment.succeeded":
        if doctor is None or tier is None:
            outcome = "unknown_doctor"
        else:
            plan = await get_plan_definition(db, tier)
            expected_paise = int(round(float(plan.price_inr) * 100))
            outcome = "applied" if (event.amount_paise == expected_paise and (event.currency or "").upper() == "INR") else "amount_mismatch"

    inserted = await db.scalar(
        insert(PaymentWebhookEvent)
        .values(
            provider=provider.name, event_id=event.event_id, event_type=event.event_type,
            doctor_id=doctor.id if doctor else None, target_tier=event.target_tier,
            amount_paise=event.amount_paise, currency=event.currency, outcome=outcome,
        )
        .on_conflict_do_nothing(constraint="uq_payment_webhook_event")
        .returning(PaymentWebhookEvent.id)
    )
    if inserted is None:
        await db.rollback()
        return {"status": "duplicate"}
    if outcome == "applied":
        doctor.plan_tier = tier
    elif outcome == "amount_mismatch":
        logger.warning("Payment webhook %s: amount or currency does not match the plan price", event.event_id)
    await db.commit()
    return {"status": outcome}
