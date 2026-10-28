"""The doctor's own brand colours (picked at sign-up or in Settings -> Brand), and the image
provider every AI picture of theirs goes through, so pictures are made in those colours.

Only colours the doctor chose count: the palette name Brand preferences start with is a
default, not a choice, so a doctor who picked nothing gets pictures as before."""

import colorsys
import dataclasses

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.settings import DoctorSettings
from app.schemas.settings import BrandColors
from app.services.providers.common import ImageSpec, RenderedImage
from app.services.providers.image_generation.base import ImageGenerationProvider

# FLUX reads colour names more reliably than hex codes, so a picture spec names each colour
# and gives its code.
_HUES = (
    (15, "red"), (40, "orange"), (65, "yellow"), (160, "green"), (195, "teal"),
    (250, "blue"), (290, "purple"), (335, "pink"), (360, "red"),
)


def chosen_colours(brand_preferences: dict | None) -> list[str]:
    """The colours the doctor picked, in their order: their brand colours, then the ends of
    their gradients. Empty when they picked none. Unreadable values are skipped."""
    brand = brand_preferences or {}
    colours: list[str] = []
    try:
        colours += BrandColors.model_validate({"brand_colors": brand.get("brand_colors") or []}).brand_colors
    except ValueError:
        pass
    gradients = list(brand.get("brand_gradients") or [])
    if brand.get("brand_gradient"):
        gradients.insert(0, brand["brand_gradient"])
    for gradient in gradients:
        try:
            g = BrandColors.model_validate({"brand_gradient": gradient}).brand_gradient
        except ValueError:
            continue
        colours += [g.from_color, g.to_color]
    return list(dict.fromkeys(colours))


def colour_name(hex_color: str) -> str:
    """A plain name for a colour, like "deep blue" or "light green"."""
    r, g, b = (int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    hue, lightness, saturation = colorsys.rgb_to_hls(r, g, b)
    if lightness < 0.13:
        return "near-black"
    if saturation < 0.15:
        return "white" if lightness > 0.9 else "light grey" if lightness > 0.6 else "grey"
    name = next(label for limit, label in _HUES if hue * 360 < limit)
    if lightness < 0.35:
        return f"deep {name}"
    return f"light {name}" if lightness > 0.75 else name


def colour_note(colours: list[str]) -> str:
    """The line added to a picture's style so it's made in the doctor's colours."""
    named = ", ".join(f"{colour_name(c)} ({c})" for c in colours)
    return (
        f"Colour palette: the clinic's brand colours only, {named}. Use them for the background, "
        "clothing, objects and accents, in place of any other colour scheme."
    )


def with_colours(spec: ImageSpec, colours: list[str]) -> ImageSpec:
    if not colours:
        return spec
    return dataclasses.replace(spec, style=f"{spec.style}. {colour_note(colours)}")


class BrandColouredImages(ImageGenerationProvider):
    """Wraps the image provider so every picture follows the doctor's chosen colours."""

    def __init__(self, provider: ImageGenerationProvider, colours: list[str]) -> None:
        self.provider = provider
        self.colours = colours

    async def generate_images(self, prompt: str, count: int) -> list[str]:
        return await self.provider.generate_images(f"{prompt}. {colour_note(self.colours)}", count)

    async def generate_images_from_specs(self, specs: list[ImageSpec]) -> list[str]:
        return await self.provider.generate_images_from_specs([with_colours(s, self.colours) for s in specs])

    async def render_images(self, specs: list[ImageSpec]) -> list[RenderedImage]:
        return await self.provider.render_images([with_colours(s, self.colours) for s in specs])


def in_brand_colours(provider: ImageGenerationProvider, colours: list[str]) -> ImageGenerationProvider:
    """The image provider in the doctor's colours when they picked any, else as it is."""
    return BrandColouredImages(provider, colours) if colours else provider


async def doctor_colours(db: AsyncSession, doctor_id: int) -> list[str]:
    brand = await db.scalar(select(DoctorSettings.brand_preferences).where(DoctorSettings.doctor_id == doctor_id))
    return chosen_colours(brand)
