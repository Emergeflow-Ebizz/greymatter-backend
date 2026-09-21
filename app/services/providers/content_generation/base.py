from abc import ABC, abstractmethod
from typing import Any


class ContentGenerationProvider(ABC):
    """Text-generation backend: idea suggestions, strategy, captions, video scripts.
    Implement one adapter per real provider (e.g. OpenAIContentProvider) and select it
    via the CONTENT_PROVIDER env var — call sites never change."""

    @abstractmethod
    async def generate_ideas(self, specialization: str, count: int) -> list[dict[str, str]]:
        """Return `count` {topic, label} suggestions for a doctor's specialization."""

    @abstractmethod
    async def generate_strategy(self, topic: str, content_type: str, audience: str, tone: str) -> str:
        """Return a short strategy/angle paragraph for the given topic and content type."""

    @abstractmethod
    async def generate_caption(self, topic: str, language: str) -> dict[str, Any]:
        """Return {caption, hashtags} for the topic in the target language."""

    @abstractmethod
    async def generate_video_script(self, topic: str, tone: str) -> dict[str, Any]:
        """Return a beat-by-beat script: {beats: [{t, label, text}]}."""

    @abstractmethod
    async def generate_carousel_slides(self, topic: str, content_type: str) -> list[dict[str, str]]:
        """Return slide text for a Carousel/Reel-style multi-slide asset."""
