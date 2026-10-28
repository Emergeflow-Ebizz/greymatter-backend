from functools import lru_cache

from app.core.config import settings
from app.services.providers.image_generation.base import ImageGenerationProvider
from app.services.providers.image_generation.mock_provider import MockImageGenerationProvider


@lru_cache
def get_image_generation_provider() -> ImageGenerationProvider:
    if settings.image_provider == "mock":
        return MockImageGenerationProvider()
    if settings.image_provider == "replicate":
        from app.services.providers.image_generation.replicate_provider import ReplicateFluxImageProvider

        if not settings.replicate_api_token:
            raise ValueError("REPLICATE_API_TOKEN must be set when IMAGE_PROVIDER=replicate")
        return ReplicateFluxImageProvider(api_token=settings.replicate_api_token, model=settings.replicate_image_model)
    # if settings.image_provider == "stability":
    #     from app.services.providers.image_generation.stability_provider import StabilityImageProvider
    #     return StabilityImageProvider(api_key=settings.stability_api_key)
    raise ValueError(f"Unknown image provider: {settings.image_provider}")
