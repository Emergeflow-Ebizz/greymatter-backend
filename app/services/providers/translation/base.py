from abc import ABC, abstractmethod


class TranslationError(RuntimeError):
    """The translation service failed or refused the request. `str(exc)` is safe to show
    to the doctor: it never carries the API key."""


class TranslationProvider(ABC):
    """Machine translation for patient-facing copy, selected via TRANSLATION_PROVIDER.
    Languages are the app's names (Language enum values such as "Hindi"), not codes."""

    @abstractmethod
    async def translate_texts(self, texts: list[str], source_language: str, target_language: str) -> list[str]:
        """Translate each text, returning a list in the same order. Empty texts stay empty,
        line breaks are kept, and URLs, #hashtags and @handles are left untouched."""
