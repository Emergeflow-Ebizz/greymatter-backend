from sqlalchemy import Enum, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.enums import ContentType, PlanTier


class Template(Base):
    __tablename__ = "templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    category: Mapped[ContentType] = mapped_column(Enum(ContentType, name="content_type"))
    required_tier: Mapped[PlanTier] = mapped_column(Enum(PlanTier, name="plan_tier"))
    description: Mapped[str] = mapped_column(String(500))
