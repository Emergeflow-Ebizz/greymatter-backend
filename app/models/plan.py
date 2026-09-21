from sqlalchemy import Enum, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.enums import PlanTier


class PlanDefinition(Base):
    """Static catalog of plan tiers and their monthly limits. Seeded, not user-editable."""

    __tablename__ = "plan_definitions"

    tier: Mapped[PlanTier] = mapped_column(Enum(PlanTier, name="plan_tier"), primary_key=True)
    monthly_credits: Mapped[int] = mapped_column(Integer)
    monthly_images: Mapped[int] = mapped_column(Integer)
    storage_gb: Mapped[int] = mapped_column(Integer)
    price_inr: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    unlocked_template_tiers: Mapped[str] = mapped_column(String(100))
    """Comma-separated PlanTier values this plan's templates unlock, e.g. 'FREE,PRO'."""
