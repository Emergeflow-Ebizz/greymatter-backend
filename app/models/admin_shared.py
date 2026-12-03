"""Tables the admin panel (docore-admin-backend) owns and this app reads or writes.

They are created by the ADMIN service's migrations, never by this app's: so they live on
their own declarative base, outside `Base.metadata`, and this app's Alembic and test schema
never create, alter or drop them. Foreign keys are left out for the same reason (the ids
still refer to doctors and content_projects). Column meanings: docore-admin-backend
app/models/contract.py and app/models/admin.py.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Integer, Numeric, String, Text, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class AdminSharedBase(DeclarativeBase):
    pass


class AIUsageEvent(AdminSharedBase):
    """One call to an AI provider, successful or not. Powers the admin's AI cost dashboard,
    cost per post and failed-generation views."""

    __tablename__ = "ai_usage_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    doctor_id: Mapped[int | None] = mapped_column(Integer)
    project_id: Mapped[int | None] = mapped_column(Integer)
    provider: Mapped[str] = mapped_column(String(50))
    model: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(10))
    """'text' | 'image'."""
    operation: Mapped[str | None] = mapped_column(String(50))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    images: Mapped[int] = mapped_column(Integer, default=0)
    cost: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=0)
    """Provider cost of this call in USD."""
    succeeded: Mapped[bool] = mapped_column(Boolean, default=True)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PublishEvent(AdminSharedBase):
    """One publish to Instagram/Facebook, or one download. Powers publishing history, the
    doctor journey's "published" step and cost per published post."""

    __tablename__ = "publish_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    doctor_id: Mapped[int] = mapped_column(Integer)
    project_id: Mapped[int | None] = mapped_column(Integer)
    destination: Mapped[str] = mapped_column(String(16))
    """'instagram' | 'facebook' | 'device'."""
    content_type: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))
    """'published' | 'downloaded' | 'failed'."""
    remote_id: Mapped[str | None] = mapped_column(String(255))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PlanSettings(AdminSharedBase):
    """Plan details set in the admin panel that plan_definitions has no columns for. Read only here."""

    __tablename__ = "admin_plan_settings"

    tier: Mapped[str] = mapped_column(String(16), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(64))
    features: Mapped[list] = mapped_column(JSON, default=list)
    is_available: Mapped[bool] = mapped_column(Boolean, default=True)
    """False hides the plan from new sign-ups and upgrades; doctors already on it keep it."""
