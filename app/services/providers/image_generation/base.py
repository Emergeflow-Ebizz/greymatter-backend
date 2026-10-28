from abc import ABC, abstractmethod

from app.services.providers.common import ImageSpec, RenderedImage


class ImageGenerationError(RuntimeError):
    """An image couldn't be made even after retrying (the service stayed busy or refused
    the picture). `str(exc)` is shown to the doctor as-is; it never contains a key."""


class ImageGenerationProvider(ABC):
    """Image-generation backend, selected via the IMAGE_PROVIDER env var."""

    @abstractmethod
    async def generate_images(self, prompt: str, count: int) -> list[str]:
        """Return `count` URLs (or storage keys) for generated images matching `prompt`."""

    @abstractmethod
    async def generate_images_from_specs(self, specs: list[ImageSpec]) -> list[str]:
        """Render one image per `ImageSpec`, independently and in parallel, returning URLs
        in the same order as `specs`. Implementations should fan the specs out concurrently
        (e.g. `asyncio.gather`) rather than awaiting them one at a time."""

    @abstractmethod
    async def render_images(self, specs: list[ImageSpec]) -> list[RenderedImage]:
        """As generate_images_from_specs, but returns the image bytes instead of storing
        them - for carousel backgrounds, which the caller files in the project's studio
        image library."""
