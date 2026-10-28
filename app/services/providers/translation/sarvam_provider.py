import asyncio
import re

import httpx

from app.services.providers.translation.base import TranslationError, TranslationProvider

_TRANSLATE_URL = "https://api.sarvam.ai/translate"

# Every language Sarvam translates, by the app's language name. The app offers the ones in
# the Language enum; the rest are here so adding one to the enum needs no change here.
LANGUAGE_CODES = {
    "English": "en-IN", "Hindi": "hi-IN", "Marathi": "mr-IN", "Bengali": "bn-IN", "Gujarati": "gu-IN",
    "Kannada": "kn-IN", "Malayalam": "ml-IN", "Odia": "od-IN", "Punjabi": "pa-IN", "Tamil": "ta-IN",
    "Telugu": "te-IN", "Assamese": "as-IN", "Bodo": "brx-IN", "Dogri": "doi-IN", "Konkani": "kok-IN",
    "Kashmiri": "ks-IN", "Maithili": "mai-IN", "Manipuri": "mni-IN", "Nepali": "ne-IN", "Sanskrit": "sa-IN",
    "Santali": "sat-IN", "Sindhi": "sd-IN", "Urdu": "ur-IN",
}
_MAX_INPUT_CHARS = {"mayura:v1": 1000, "sarvam-translate:v1": 2000}

# Left exactly as written: links, hashtags and handles must not be translated.
# (A tag runs to the next space: \w alone would cut Devanagari tags at their vowel signs.)
_KEEP = re.compile(r"(https?://\S+|www\.\S+|[#@][^\s#@]+)")
_HAS_WORDS = re.compile(r"[^\W\d_]")
_SENTENCE_END = re.compile(r"(?<=[.!?।])\s+")

_CONCURRENCY = 4
_RETRIES = 2


class SarvamTranslationProvider(TranslationProvider):
    """Sarvam AI's /translate endpoint (https://docs.sarvam.ai). It takes one plain string
    per request, so each line is translated on its own (keeping the layout) and the
    untranslatable parts (URLs, hashtags) are cut out and put back around the result.
    Numbers stay in international digits so readings like 120/80 survive unchanged."""

    def __init__(
        self, api_key: str, model: str = "sarvam-translate:v1", transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._max_chars = _MAX_INPUT_CHARS.get(model, 1000)
        self._transport = transport

    async def translate_texts(self, texts: list[str], source_language: str, target_language: str) -> list[str]:
        if source_language == target_language:
            return list(texts)
        source, target = _code(source_language), _code(target_language)

        # Every distinct piece is translated once, all of them concurrently.
        pieces = [self._pieces(text) for text in texts]
        unique = sorted({piece for text_pieces in pieces for piece, translate in text_pieces if translate})
        semaphore = asyncio.Semaphore(_CONCURRENCY)
        async with httpx.AsyncClient(timeout=30, transport=self._transport) as client:
            results = await asyncio.gather(*(self._translate(client, semaphore, p, source, target) for p in unique))
        done = dict(zip(unique, results, strict=True))
        return ["".join(done[p] if translate else p for p, translate in text_pieces) for text_pieces in pieces]

    def _pieces(self, text: str) -> list[tuple[str, bool]]:
        """Split text into (piece, needs_translation). Line breaks, surrounding spaces,
        kept tokens and number-only bits pass through; each run of wording is one piece,
        cut at sentence ends when it is longer than the model accepts."""
        out: list[tuple[str, bool]] = []
        for part in re.split(r"(\n+)", text or ""):
            for segment in _KEEP.split(part):
                if not segment:
                    continue
                if _KEEP.fullmatch(segment) or not _HAS_WORDS.search(segment):
                    out.append((segment, False))
                    continue
                words = segment.strip()
                lead, trail = segment[: segment.index(words)], segment[segment.index(words) + len(words):]
                if lead:
                    out.append((lead, False))
                for i, chunk in enumerate(self._chunks(words)):
                    if i:
                        out.append((" ", False))
                    out.append((chunk, True))
                if trail:
                    out.append((trail, False))
        return out

    def _chunks(self, text: str) -> list[str]:
        if len(text) <= self._max_chars:
            return [text]
        chunks: list[str] = []
        current = ""
        for sentence in _SENTENCE_END.split(text):
            while len(sentence) > self._max_chars:  # one enormous sentence: hard cut
                chunks.append(sentence[: self._max_chars])
                sentence = sentence[self._max_chars:]
            if current and len(current) + 1 + len(sentence) > self._max_chars:
                chunks.append(current)
                current = sentence
            else:
                current = f"{current} {sentence}" if current else sentence
        if current:
            chunks.append(current)
        return chunks

    async def _translate(
        self, client: httpx.AsyncClient, semaphore: asyncio.Semaphore, text: str, source: str, target: str
    ) -> str:
        body = {
            "input": text,
            "source_language_code": source,
            "target_language_code": target,
            "model": self._model,
            "mode": "formal",  # the only mode sarvam-translate:v1 supports
            "numerals_format": "international",
        }
        async with semaphore:
            for attempt in range(_RETRIES + 1):
                try:
                    response = await client.post(_TRANSLATE_URL, json=body, headers={"api-subscription-key": self._api_key})
                except httpx.HTTPError as exc:
                    if attempt == _RETRIES:
                        raise TranslationError(f"Couldn't reach the translation service ({type(exc).__name__}).") from exc
                else:
                    if response.status_code == 200:
                        translated = (response.json() or {}).get("translated_text")
                        if not isinstance(translated, str) or not translated.strip():
                            raise TranslationError("The translation service returned an empty translation.")
                        return translated.strip()
                    if response.status_code not in (429, 500, 502, 503, 504) or attempt == _RETRIES:
                        raise TranslationError(_error_message(response))
                await asyncio.sleep(1.5 * (attempt + 1))
        raise AssertionError("unreachable")


def _code(language: str) -> str:
    try:
        return LANGUAGE_CODES[language]
    except KeyError:
        raise TranslationError(f"{language} isn't a language the translation service supports.") from None


def _error_message(response: httpx.Response) -> str:
    if response.status_code == 429:
        return "The translation service's quota or rate limit was reached. Try again shortly."
    if response.status_code in (401, 403):
        return "The translation service rejected the API key (check SARVAM_API_KEY)."
    try:
        detail = (response.json().get("error") or {}).get("message")
    except (ValueError, AttributeError):
        detail = None
    return f"Translation failed ({response.status_code})" + (f": {detail}" if detail else ".")
