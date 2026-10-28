from datetime import date

from sqlalchemy import Date, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class TrendingTopic(Base):
    """One doctor's trending topic for one week: a real news article in their specialty,
    found for them alone (never one a colleague in the same specialty got that week).

    Rows with no doctor are the old shared, hand-seeded feed; nothing shows them now."""

    __tablename__ = "trending_topics"

    id: Mapped[int] = mapped_column(primary_key=True)
    topic: Mapped[str] = mapped_column(String(255))
    genre: Mapped[str] = mapped_column(String(100))
    """What the clients show under the topic: the publisher."""
    growth: Mapped[str] = mapped_column(String(20))
    """The short label the clients show beside it: the publication date, e.g. 'Oct 21'."""

    doctor_id: Mapped[int | None] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), index=True)
    week_start: Mapped[date | None] = mapped_column(Date, index=True)
    specialization: Mapped[str | None] = mapped_column(String(255))
    """The specialty it was found for, so colleagues in it that week get different articles."""
    rank: Mapped[int] = mapped_column(Integer, default=0)
    description: Mapped[str | None] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(String(1000))
    source_name: Mapped[str | None] = mapped_column(String(255))
    published_at: Mapped[str | None] = mapped_column(String(64))
