from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class PaymentWebhookEvent(Base):
    """Every verified payment webhook, once. The unique (provider, event_id) makes a replayed
    or retried event a no-op instead of a second plan change."""

    __tablename__ = "payment_webhook_events"
    __table_args__ = (UniqueConstraint("provider", "event_id", name="uq_payment_webhook_event"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(32))
    event_id: Mapped[str] = mapped_column(String(128))
    event_type: Mapped[str] = mapped_column(String(64))
    doctor_id: Mapped[int | None] = mapped_column(ForeignKey("doctors.id", ondelete="SET NULL"), index=True)
    target_tier: Mapped[str | None] = mapped_column(String(16))
    amount_paise: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str | None] = mapped_column(String(8))
    outcome: Mapped[str] = mapped_column(String(32))
    """applied | ignored | amount_mismatch | unknown_doctor"""
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
