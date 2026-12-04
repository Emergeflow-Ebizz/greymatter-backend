from pydantic import BaseModel, ConfigDict

from app.models.enums import PlanTier


class PlanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    tier: PlanTier
    monthly_credits: int
    monthly_images: int
    storage_gb: int
    price_inr: float
    unlocked_template_tiers: list[PlanTier]
    display_name: str | None = None
    """The plan's name as set in the admin panel; None means use the tier's own name."""
    features: list[str] = []
    """Benefit lines set in the admin panel, e.g. 'Priority generation'."""
    available: bool = True
    """False: the admin has stopped offering this plan. Doctors already on it keep it, but
    nobody can sign up for or move to it."""


class UsageOut(BaseModel):
    plan_tier: PlanTier
    credits_used: int
    credits_limit: int
    images_used: int
    images_limit: int
    credits_percent: float
    images_percent: float
    beta: bool = False
    """Plans and billing are off for beta testing: no limits apply and upgrading is refused."""


class CheckoutRequest(BaseModel):
    target_tier: PlanTier


class CheckoutResponse(BaseModel):
    checkout_url: str | None
    status: str
