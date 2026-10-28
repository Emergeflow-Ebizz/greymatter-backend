import json
from unittest.mock import patch

import httpx
import pytest

from app.models.enums import AssetKey, Language
from app.services import localization
from app.services.providers.translation.base import TranslationError
from app.services.providers.translation.sarvam_provider import LANGUAGE_CODES, SarvamTranslationProvider


def _sarvam(handler=None):
    """A provider whose fake Sarvam 'translates' by wrapping the text: Hello -> <hi-IN:Hello>."""
    calls: list[dict] = []

    def default(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append({"body": body, "key": request.headers.get("api-subscription-key")})
        return httpx.Response(200, json={"translated_text": f"<{body['target_language_code']}:{body['input']}>"})

    return SarvamTranslationProvider(api_key="sk-sarvam", transport=httpx.MockTransport(handler or default)), calls


def test_every_app_language_has_a_sarvam_code():
    assert all(language.value in LANGUAGE_CODES for language in Language)


@pytest.mark.asyncio
async def test_translates_wording_but_keeps_layout_links_tags_and_numbers():
    provider, calls = _sarvam()
    caption = "Know your numbers. #BloodPressure\n\nSource: The Hindu - https://thehindu.com/x?a=1\n120/80"

    [out, empty, heading] = await provider.translate_texts([caption, "", "Know your numbers."], "English", "Hindi")

    assert out == "<hi-IN:Know your numbers.> #BloodPressure\n\n<hi-IN:Source: The Hindu -> https://thehindu.com/x?a=1\n120/80"
    assert empty == "" and heading == "<hi-IN:Know your numbers.>"
    assert len(calls) == 2  # the repeated sentence is translated once
    body = calls[0]["body"]
    assert body["source_language_code"] == "en-IN" and body["model"] == "sarvam-translate:v1"
    assert body["mode"] == "formal" and body["numerals_format"] == "international"
    assert calls[0]["key"] == "sk-sarvam"


@pytest.mark.asyncio
async def test_long_text_is_split_at_sentences_under_the_model_limit():
    provider, calls = _sarvam()
    text = " ".join(f"Sentence number {i} is here." for i in range(150))  # about 4,000 characters

    [out] = await provider.translate_texts([text], "English", "Marathi")

    assert len(calls) >= 2 and all(len(c["body"]["input"]) <= 2000 for c in calls)
    assert out.count("<mr-IN:") == len(calls)


@pytest.mark.asyncio
async def test_same_language_and_unknown_language():
    provider, calls = _sarvam()
    assert await provider.translate_texts(["Hi"], "Hindi", "Hindi") == ["Hi"] and not calls
    with pytest.raises(TranslationError, match="Klingon"):
        await provider.translate_texts(["Hi"], "English", "Klingon")


@pytest.mark.asyncio
async def test_errors_are_readable_and_never_include_the_key():
    provider, _ = _sarvam(lambda request: httpx.Response(403, json={"error": {"message": "Invalid key sk-sarvam"}}))
    with pytest.raises(TranslationError) as exc:
        await provider.translate_texts(["Hello"], "English", "Hindi")
    assert "SARVAM_API_KEY" in str(exc.value) and "sk-sarvam" not in str(exc.value)


@pytest.mark.asyncio
async def test_rate_limit_is_retried():
    replies = iter([httpx.Response(429, json={}), httpx.Response(200, json={"translated_text": "नमस्ते"})])
    provider, _ = _sarvam(lambda request: next(replies))
    with patch("app.services.providers.translation.sarvam_provider.asyncio.sleep"):
        assert await provider.translate_texts(["Hello"], "English", "Hindi") == ["नमस्ते"]


@pytest.mark.asyncio
async def test_localize_assets_translates_patient_text_only():
    provider, _ = _sarvam()
    assets = {
        AssetKey.CAROUSEL: {"slides": [{"heading": "Hello", "body": "World", "image_url": "https://img/1.png"}]},
        AssetKey.SCRIPT: {"beats": [{"t": "0-3s", "label": "Hook", "text": "Hello"}]},
        AssetKey.CAPTION: {"caption": "World", "hashtags": ["#Heart"]},
        AssetKey.IMAGES: {"urls": ["https://img/2.png"]},
    }
    with patch.object(localization, "get_translation_provider", return_value=provider):
        out = await localization.localize_assets(assets, "Hindi")
        untouched = await localization.localize_assets(assets, "English")

    assert out[AssetKey.CAROUSEL]["slides"][0] == {"heading": "<hi-IN:Hello>", "body": "<hi-IN:World>", "image_url": "https://img/1.png"}
    assert out[AssetKey.SCRIPT]["beats"][0] == {"t": "0-3s", "label": "Hook", "text": "<hi-IN:Hello>"}
    assert out[AssetKey.CAPTION] == {"caption": "<hi-IN:World>", "hashtags": ["#Heart"]}
    assert out[AssetKey.IMAGES] is assets[AssetKey.IMAGES]
    assert assets[AssetKey.CAROUSEL]["slides"][0]["heading"] == "Hello"  # the input isn't modified
    assert untouched is assets


@pytest.mark.asyncio
async def test_generation_asks_for_english_only_when_sarvam_translates():
    provider, _ = _sarvam()
    with patch.object(localization, "get_translation_provider", return_value=provider):
        assert localization.generation_language("Hindi") == "English"
        assert localization.generation_language("English") == "English"
    with patch.object(localization, "get_translation_provider", return_value=None):
        assert localization.generation_language("Marathi") == "Marathi"


@pytest.mark.asyncio
async def test_variant_translation_uses_sarvam_from_the_project_language():
    provider, calls = _sarvam()
    with patch.object(localization, "get_translation_provider", return_value=provider):
        out = await localization.translate_variant(
            None, [{"heading": "Hello", "body": ""}], "World", ["#Heart"], "English", "Marathi"
        )
    assert out == {"slides": [{"heading": "<mr-IN:Hello>", "body": ""}], "caption": "<mr-IN:World>", "hashtags": ["#Heart"]}
    assert {c["body"]["source_language_code"] for c in calls} == {"en-IN"}
