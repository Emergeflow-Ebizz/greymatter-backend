from app.services.providers.image_generation.base import ImageGenerationProvider


class MockImageGenerationProvider(ImageGenerationProvider):
    async def generate_images(self, prompt: str, count: int) -> list[str]:
        slug = prompt.lower().replace(" ", "-")[:40]
        return [f"https://placeholder.medscribe.local/images/{slug}-{i}.png" for i in range(count)]
