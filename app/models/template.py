from sqlalchemy import Boolean, Enum, String
from sqlalchemy.dialects.postgresql import JSONB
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
    layout: Mapped[str | None] = mapped_column(String(32))
    """A designed carousel template's key (app/services/carousel_templates.py): its slides
    are generated and drawn in that design. None = a plain library entry."""
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    """Retired templates stay for the projects that used them but aren't offered again."""
    design_pages: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))
    """An uploaded design (app/services/template_designs.py): the storage keys of its page
    images, in order. A carousel made with it gets page 1 behind its cover and the other
    pages, in turn, behind the rest. Uploaded by the admin panel; never with a layout."""
