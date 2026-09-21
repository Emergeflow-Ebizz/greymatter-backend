from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class TrendingTopic(Base):
    __tablename__ = "trending_topics"

    id: Mapped[int] = mapped_column(primary_key=True)
    topic: Mapped[str] = mapped_column(String(255))
    genre: Mapped[str] = mapped_column(String(100))
    growth: Mapped[str] = mapped_column(String(20))
    """Display string like '+182%', matching the mockup."""
