from pydantic import BaseModel, ConfigDict

from app.models.enums import ContentType, PlanTier


class TemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    category: ContentType
    required_tier: PlanTier
    description: str
    unlocked: bool
    layout: str | None = None
    """A designed carousel template's key, or None for a plain one."""
    design_pages: list[str] = []
    """An uploaded design's page images, in order (page 1 = the cover). Empty for none."""
