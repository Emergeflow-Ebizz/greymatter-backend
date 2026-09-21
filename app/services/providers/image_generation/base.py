from abc import ABC, abstractmethod


class ImageGenerationProvider(ABC):
    """Image-generation backend, selected via the IMAGE_PROVIDER env var."""

    @abstractmethod
    async def generate_images(self, prompt: str, count: int) -> list[str]:
        """Return `count` URLs (or storage keys) for generated images matching `prompt`."""
