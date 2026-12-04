from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

HexColor = Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]

MAX_BRAND_COLORS = 8
MAX_BRAND_GRADIENTS = 6


class BrandGradient(BaseModel):
    """The doctor's gradient, picked on the colour wheel or from two brand colours."""

    from_color: HexColor
    to_color: HexColor
    angle: int = Field(default=160, ge=0, le=360)

    @field_validator("from_color", "to_color")
    @classmethod
    def _upper(cls, value: str) -> str:
        return value.upper()


class BrandColors(BaseModel):
    """The colour part of Brand preferences, chosen at sign-up and in Settings -> Brand.
    Carousels drawn without a background photo use them (see app/services/studio_design.py)."""

    brand_colors: list[HexColor] = Field(default_factory=list, max_length=MAX_BRAND_COLORS)
    brand_gradient: BrandGradient | None = None
    """The main gradient: carousels without a photo are drawn on it."""
    brand_gradients: list[BrandGradient] = Field(default_factory=list, max_length=MAX_BRAND_GRADIENTS)
    """Every gradient the doctor picked (several can be chosen at sign-up); the Content
    Studio offers them all in the brand kit."""

    @field_validator("brand_colors")
    @classmethod
    def _distinct_upper(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(v.upper() for v in values))

    @field_validator("brand_gradients")
    @classmethod
    def _distinct_gradients(cls, values: list[BrandGradient]) -> list[BrandGradient]:
        return list({(g.from_color, g.to_color, g.angle): g for g in values}.values())


class DoctorSettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    preferred_languages: list[str]
    default_language: str
    default_content_type: str
    default_tone: str
    always_append_citations: bool
    disclaimer_text: str
    brand_preferences: dict
    app_preferences: dict


class DoctorSettingsUpdate(BaseModel):
    preferred_languages: list[str] | None = None
    default_language: Annotated[str, Field(max_length=20)] | None = None
    default_content_type: Annotated[str, Field(max_length=50)] | None = None
    default_tone: Annotated[str, Field(max_length=50)] | None = None
    always_append_citations: bool | None = None
    disclaimer_text: Annotated[str, Field(max_length=500)] | None = None
    brand_preferences: dict | None = None
    """Replaces the whole group. `brand_colors` and `brand_gradient`, when present, are
    validated as BrandColors."""
    app_preferences: dict | None = None
