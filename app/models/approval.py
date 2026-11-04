from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base

PENDING, APPROVED, CHANGES_REQUESTED = "pending", "approved", "changes_requested"


class ApprovalRequest(Base):
    """One approval email: the projects sent to the doctor together, opened with the link's
    token. Only the token's SHA-256 is stored, so a database read never gives a usable link."""

    __tablename__ = "approval_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    sent_to: Mapped[str] = mapped_column(String(255))
    message: Mapped[str | None] = mapped_column(Text)
    """A note shown above the projects in the email and on the review page."""
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    items: Mapped[list["ApprovalItem"]] = relationship(
        back_populates="request", cascade="all, delete-orphan", order_by="ApprovalItem.id"
    )


class ApprovalItem(Base):
    """One project of an approval email and the doctor's decision on it."""

    __tablename__ = "approval_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("approval_requests.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("content_projects.id", ondelete="CASCADE"), index=True)
    decision: Mapped[str] = mapped_column(String(20), default=PENDING)
    """pending | approved | changes_requested."""
    comment: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Set when the ask no longer stands while still pending: the project was edited or
    regenerated, approved in the app, or sent again in a newer email. A voided item can't be
    decided and isn't shown on the review page."""

    request: Mapped["ApprovalRequest"] = relationship(back_populates="items")
