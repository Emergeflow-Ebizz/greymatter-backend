from functools import lru_cache

from app.core.config import settings
from app.services.providers.image_generation.base import ImageGenerationProvider
from app.services.providers.image_generation.mock_provider import MockImageGenerationProvider


@lru_cache
def get_image_generation_provider() -> ImageGenerationProvider:
    if settings.image_provider == "mock":
        return MockImageGenerationProvider()
    # if settings.image_provider == "stability":
    #     from app.services.providers.image_generation.stability_provider import StabilityImageProvider
    #     return StabilityImageProvider(api_key=settings.stability_api_key)
    raise ValueError(f"Unknown image provider: {settings.image_provider}")
