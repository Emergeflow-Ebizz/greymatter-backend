"""Who writes patient copy in a language other than English.

TRANSLATION_PROVIDER=sarvam: the content model always writes English, and Sarvam
translates the patient-facing text (slides, captions, script lines) into the project's
language. Hashtags stay as the content model wrote them, and so do the doctor-facing
parts (the strategy and the script's beat labels).

TRANSLATION_PROVIDER=content (the default): nothing is translated here. The content
provider is asked for the target language directly, and Content Studio variants use its
own translate_content.
"""

import copy
from typing import Any

from app.models.enums import AssetKey, Language
from app.services.carousel_templates import get_path, set_path, template_text_paths
from app.services.providers.content_generation.base import ContentGenerationProvider
from app.services.providers.translation.registry import get_translation_provider

ENGLISH = Language.ENGLISH.value


def translator_handles(language: str) -> bool:
    """True when copy for `language` is written in English and then machine-translated."""
    return language != ENGLISH and get_translation_provider() is not None


def generation_language(language: str) -> str:
    """The language to ask the content model to write in."""
    return ENGLISH if translator_handles(language) else language


async def localize_assets(content_by_key: dict[AssetKey, dict], language: str) -> dict[AssetKey, dict]:
    """Translates every text asset of a freshly generated project in one batch. Assets
    are returned untouched when the translator isn't in charge of `language`."""
    if not translator_handles(language):
        return content_by_key
    out = dict(content_by_key)
    jobs = [(key, content) for key, content in content_by_key.items() if key in _TEXT_FIELDS]
    texts, slots = [], []
    for key, content in jobs:
        for path in _text_paths(key, content):
            texts.append(_get(content, path))
            slots.append((key, path))
    translated = await get_translation_provider().translate_texts(texts, ENGLISH, language)
    for key, _ in jobs:
        out[key] = _copy(content_by_key[key])
    for (key, path), text in zip(slots, translated, strict=True):
        _set(out[key], path, text)
    if AssetKey.CAROUSEL in out:
        _mirror_templates(out[AssetKey.CAROUSEL])
    return out


async def localize_text(text: str, language: str) -> str:
    """One piece of the doctor's own patient-facing text (the caption disclaimer), in the
    project's language when the translator is in charge of it."""
    if not text.strip() or not translator_handles(language):
        return text
    [translated] = await get_translation_provider().translate_texts([text], ENGLISH, language)
    return translated


async def localize_asset(key: AssetKey, content: dict, language: str) -> dict:
    """One regenerated asset, as in localize_assets."""
    return (await localize_assets({key: content}, language))[key]


async def translate_variant(
    content_provider: ContentGenerationProvider,
    slides: list[dict[str, str]],
    caption: str,
    hashtags: list[str],
    source_language: str,
    target_language: str,
) -> dict[str, Any]:
    """A Content Studio language variant: {slides: [{heading, body}], caption, hashtags}.
    A designed template's slides keep their fields (and pictures), translated one by one."""
    translator = get_translation_provider()
    if any(isinstance(s.get("template"), dict) for s in slides):
        return await _translate_template_variant(content_provider, translator, slides, caption, hashtags,
                                                 source_language, target_language)
    if translator is None:
        return await content_provider.translate_content(slides, caption, hashtags, target_language)
    texts = [text for s in slides for text in (s["heading"], s["body"])] + [caption]
    translated = await translator.translate_texts(texts, source_language, target_language)
    return {
        "slides": [{"heading": translated[2 * i], "body": translated[2 * i + 1]} for i in range(len(slides))],
        "caption": translated[-1],
        "hashtags": list(hashtags),
    }



async def _translate_template_variant(
    content_provider: ContentGenerationProvider,
    translator,
    slides: list[dict],
    caption: str,
    hashtags: list[str],
    source_language: str,
    target_language: str,
) -> dict[str, Any]:
    out = {"slides": copy.deepcopy(slides)}
    paths = [(i, p) for i, s in enumerate(out["slides"]) if isinstance(s.get("template"), dict)
             for p in template_text_paths(s["template"])]
    texts = [get_path(out["slides"][i]["template"], p) for i, p in paths] + [caption]
    if translator is None:
        translated = await content_provider.translate_texts(texts, target_language)
    else:
        translated = await translator.translate_texts(texts, source_language, target_language)
    for (i, p), text in zip(paths, translated, strict=False):
        set_path(out["slides"][i]["template"], p, text)
    _mirror_templates(out)
    return {"slides": out["slides"], "caption": translated[-1], "hashtags": list(hashtags)}


# The patient-facing text in each asset's content.
_TEXT_FIELDS = {
    AssetKey.CAROUSEL: ("slides", ("heading", "body")),
    AssetKey.REEL: ("beats", ("text",)),
    AssetKey.SCRIPT: ("beats", ("text",)),
    AssetKey.CAPTION: (None, ("caption",)),
    AssetKey.POST: (None, ("heading", "body")),
}


def _text_paths(key: AssetKey, content: dict) -> list[tuple]:
    items_field, fields = _TEXT_FIELDS[key]
    if items_field is None:
        return [(f,) for f in fields if isinstance(content.get(f), str)]
    paths = []
    for i, item in enumerate(content.get(items_field) or []):
        if key == AssetKey.CAROUSEL and isinstance(item.get("template"), dict):
            # A designed template's slide: its fields (heading/body mirror title/body).
            paths += [(items_field, i, "template", *p) for p in template_text_paths(item["template"])]
            continue
        paths += [(items_field, i, f) for f in fields if isinstance(item.get(f), str)]
    return paths


def _get(content: dict, path: tuple) -> str:
    for step in path:
        content = content[step]
    return content


def _set(content: dict, path: tuple, value: str) -> None:
    for step in path[:-1]:
        content = content[step]
    content[path[-1]] = value


def _copy(content: dict) -> dict:
    """A new dict all the way down, so translating never touches the original."""
    return copy.deepcopy(content)


def _mirror_templates(content: dict) -> None:
    for slide in content.get("slides") or []:
        if isinstance(slide.get("template"), dict):
            slide["heading"] = (slide["template"].get("title") or "")[:160]
            slide["body"] = (slide["template"].get("body") or "")[:500]
