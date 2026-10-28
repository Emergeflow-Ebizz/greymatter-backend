"""Content Studio design defaults, and the brand gradient a carousel falls back to when it
is drawn without background photos."""

import math
import random

from app.models.project import ContentProject
from app.models.settings import DoctorSettings
from app.schemas.settings import BrandColors
from app.schemas.studio import STUDIO_FONTS, GradientBackground, StudioDesign

_CORNERS = ("tl", "tr", "bl", "br")
BRAND_GRADIENT_ANGLE = 160

# Brand preferences' palette names and their colours; mirrors PALETTES in the web app's
# src/lib/studioDesign.js. Used when the doctor hasn't picked brand colours.
PALETTES = {
    "Navy / teal": ("#0D519B", "#0E9F9A"),
    "Navy / green": ("#0D519B", "#78B833"),
    "Clinic red / grey": ("#B42318", "#667085"),
    "Monochrome": ("#111928", "#667085"),
}


def default_design(project: ContentProject, prefs: DoctorSettings) -> StudioDesign:
    """Logo goes where Brand preferences put the watermark; the photo takes the opposite
    bottom corner, so a new project already looks like the doctor's brand.

    Every project gets a random typeface. It's seeded by the project id, so the pick holds
    across reloads, the project page preview and exports until the doctor saves a design."""
    logo = (prefs.brand_preferences or {}).get("watermark_position")
    logo = logo if logo in _CORNERS else "tr"
    photo = "bl" if logo == "br" else "br"
    font = random.Random(f"studio-font:{project.id}").choice(STUDIO_FONTS)
    return StudioDesign(logo_position=logo, photo_position=photo, font_family=font)


def _darker(hex_color: str, amount: float = 0.35) -> str:
    # Halves round up, as Math.round does in the web app's darkerShade (round() would go to even).
    rgb = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return "#" + "".join(f"{math.floor(c * (1 - amount) + 0.5):02X}" for c in rgb)


def brand_background(brand_preferences: dict | None) -> GradientBackground:
    """The doctor's own gradient when they picked one; else a gradient through their first two
    brand colours (one colour fades into a deeper shade of itself); else their palette's."""
    brand = brand_preferences or {}
    # Each part is read on its own, and an unreadable one is skipped: it never stops a carousel
    # being drawn (the web app's brandGradient does the same).
    gradient, picked = None, []
    try:
        gradient = BrandColors.model_validate({"brand_gradient": brand.get("brand_gradient")}).brand_gradient
    except ValueError:
        pass
    try:
        picked = BrandColors.model_validate({"brand_colors": brand.get("brand_colors") or []}).brand_colors
    except ValueError:
        pass
    if gradient is not None:
        return GradientBackground(kind="gradient", from_color=gradient.from_color, to_color=gradient.to_color, angle=gradient.angle)
    if len(picked) >= 2:
        start, end = picked[0], picked[1]
    elif picked:
        start, end = picked[0], _darker(picked[0])
    else:
        start, end = PALETTES.get(brand.get("palette"), PALETTES["Navy / teal"])
    return GradientBackground(kind="gradient", from_color=start, to_color=end, angle=BRAND_GRADIENT_ANGLE)
