from functools import lru_cache

from app.core.config import settings
from app.services.providers.translation.base import TranslationProvider


@lru_cache
def get_translation_provider() -> TranslationProvider | None:
    """None means "content": the content-generation provider writes other languages itself
    (the mock in development). Otherwise the content model writes English and this
    provider translates it (see app/services/localization.py)."""
    if settings.translation_provider == "content":
        return None
    if settings.translation_provider == "sarvam":
        from app.services.providers.translation.sarvam_provider import SarvamTranslationProvider

        if not settings.sarvam_api_key:
            raise ValueError("SARVAM_API_KEY must be set when TRANSLATION_PROVIDER=sarvam")
        return SarvamTranslationProvider(api_key=settings.sarvam_api_key, model=settings.sarvam_translate_model)
    raise ValueError(f"Unknown translation provider: {settings.translation_provider}")
