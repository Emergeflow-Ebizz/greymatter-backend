import asyncio
from urllib.parse import urlsplit
import logging
import random
import time
import uuid

import httpx

from app.services import admin_events
from app.services.providers.common import IMAGE_ASPECT_RATIO, ImageSpec, RenderedImage
from app.services.providers.image_generation.base import ImageGenerationError, ImageGenerationProvider
from app.services.providers.storage.registry import get_storage_provider

logger = logging.getLogger(__name__)

_DEFAULT_MODEL = "black-forest-labs/flux-1.1-pro-ultra"
_POLL_TIMEOUT_SECONDS = 120
# Replicate throttles new predictions (hard for accounts with little credit: about one at a
# time). A 429 or a passing 5xx/network error is retried with the wait Replicate asks for,
# up to this long in total per image, instead of failing the whole generation.
_RETRY_BUDGET_SECONDS = 150
_MAX_ATTEMPTS = 6
# Predictions are started one or two at a time, so a project's pictures don't all hit the
# rate limit together. Each one still runs in parallel once started.
_START_CONCURRENCY = 2
_BUSY_MESSAGE = (
    "The image service is busy right now, so the pictures couldn't be made. Nothing was saved or charged. "
    "Please try again in a minute."
)


def _retry_after(response: httpx.Response, attempt: int) -> float:
    """Seconds to wait before retrying: Replicate's own Retry-After when it sends one,
    otherwise exponential backoff with jitter."""
    header = response.headers.get("retry-after") if response is not None else None
    try:
        if header:
            return min(float(header) + random.uniform(0.2, 1.0), 30.0)
    except ValueError:
        pass
    return min(2 ** attempt + random.uniform(0, 1), 30.0)


def _prompt_for_spec(spec: ImageSpec) -> str:
    # FLUX has no negative-prompt input, so the things to avoid go at the end of the one
    # prompt. Parts that repeat an earlier one (generate_images fills several with the
    # same topic) are dropped rather than said twice.
    parts: list[str] = []
    seen: set[str] = set()
    for label, value in (("", spec.subject), ("", spec.visual_concept), ("Medical context: ", spec.medical_context),
                         ("Style: ", spec.style), ("Composition: ", spec.composition)):
        if value and value.strip().lower() not in seen:
            seen.add(value.strip().lower())
            parts.append(label + value)
    if spec.panels > 1:
        parts.append(
            f"One seamless wide panoramic scene that will be cut into {spec.panels} side-by-side portrait panels: "
            "it flows continuously from left to right with no borders, frames or split-screen, and faces and key "
            "objects sit inside one panel, never across a cut"
        )
    else:
        parts.append(f"Portrait {IMAGE_ASPECT_RATIO} frame with the main subject fully inside it")
    parts.append("Calm, uncluttered areas of soft even tone where text will be laid over the picture")
    parts.append("No words, letters or numbers anywhere in the image")
    if spec.negative_prompt:
        parts.append(f"Do not show: {spec.negative_prompt}")
    return ". ".join(p.rstrip(". ") for p in parts) + "."


def _reseeded(spec: ImageSpec) -> ImageSpec:
    from dataclasses import replace

    return replace(spec, seed=random.randint(1, 2**31 - 2))


_MAX_DOWNLOAD_BYTES = 40 * 1024 * 1024
_REPLICATE_API_HOSTS = {"api.replicate.com"}
_REPLICATE_DELIVERY_SUFFIXES = (".replicate.delivery",)
_REPLICATE_DELIVERY_HOSTS = {"replicate.delivery"}


def _host(url: str) -> str | None:
    parsed = urlsplit(url)
    return parsed.hostname.lower() if parsed.scheme == "https" and parsed.hostname else None


def _is_replicate_api(url: str) -> bool:
    return _host(url) in _REPLICATE_API_HOSTS


def _is_replicate_delivery(url: str) -> bool:
    host = _host(url)
    return bool(host) and (host in _REPLICATE_DELIVERY_HOSTS or host.endswith(_REPLICATE_DELIVERY_SUFFIXES))


class ReplicateFluxImageProvider(ImageGenerationProvider):
    """Real FLUX (via Replicate) adapter. Replicate's own output URL is temporary, so
    every generated image is downloaded straight away: render_images hands the bytes to
    the caller, generate_images_from_specs re-uploads them through the storage provider
    (S3 in production) and returns the permanent URL."""

    def __init__(self, api_token: str, model: str = _DEFAULT_MODEL, storage_key_prefix: str = "generated-images") -> None:
        self._api_token = api_token
        self._model = model
        self._storage_key_prefix = storage_key_prefix
        self._starts = asyncio.Semaphore(_START_CONCURRENCY)

    async def generate_images(self, prompt: str, count: int) -> list[str]:
        specs = [
            ImageSpec(
                subject=prompt,
                medical_context=prompt,
                visual_concept=prompt,
                style="photorealistic editorial photograph, natural light, soft colour palette",
                composition="one clear subject, generous calm space",
            )
            for _ in range(count)
        ]
        return await self.generate_images_from_specs(specs)

    async def generate_images_from_specs(self, specs: list[ImageSpec]) -> list[str]:
        rendered = await self.render_images(specs)
        storage = get_storage_provider()
        return list(await asyncio.gather(*(
            storage.upload(f"{self._storage_key_prefix}/{uuid.uuid4().hex}.{image.extension}", image.data,
                           content_type=image.content_type)
            for image in rendered
        )))

    async def render_images(self, specs: list[ImageSpec]) -> list[RenderedImage]:
        return list(await asyncio.gather(*(self._render_one(spec) for spec in specs)))

    async def _render_one(self, spec: ImageSpec) -> RenderedImage:
        try:
            temp_url = await self._run_flux(spec)
        except Exception as exc:
            await admin_events.record_image_call(
                provider="replicate", model=self._model, images=0, error=admin_events.error_note(exc)
            )
            raise
        # Replicate bills for the prediction once it has run, even if the download below fails.
        await admin_events.record_image_call(provider="replicate", model=self._model, images=1)
        return RenderedImage(data=await self._with_retries("download", lambda: self._download(temp_url)), content_type="image/jpeg")

    async def _with_retries(self, what: str, call):
        """Runs `call` again after a 429, a 5xx or a dropped connection, waiting as long as
        Replicate asks, until the retry budget runs out. Other errors fail at once."""
        deadline = time.monotonic() + _RETRY_BUDGET_SECONDS
        for attempt in range(_MAX_ATTEMPTS):
            try:
                return await call()
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status != 429 and status < 500:
                    logger.warning("Replicate %s failed with %s: %s", what, status, exc.response.text[:300])
                    raise ImageGenerationError(
                        "The image service refused the request, so the pictures couldn't be made. Nothing was saved "
                        "or charged."
                    ) from exc
                wait = _retry_after(exc.response, attempt)
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                wait = _retry_after(None, attempt)
                logger.info("Replicate %s connection problem (%s), retrying", what, type(exc).__name__)
            if time.monotonic() + wait > deadline:
                break
            logger.info("Replicate %s busy, retrying in %.1fs (attempt %s)", what, wait, attempt + 1)
            await asyncio.sleep(wait)
        raise ImageGenerationError(_BUSY_MESSAGE)

    def _input_for(self, spec: ImageSpec) -> dict:
        # JPEG: a 4MP panorama is several MB as PNG and looks the same as a high-quality JPEG.
        flux_input: dict = {"prompt": _prompt_for_spec(spec), "aspect_ratio": spec.aspect_ratio, "output_format": "jpg"}
        if spec.seed is not None:
            flux_input["seed"] = spec.seed
        if "ultra" in self._model:
            flux_input["safety_tolerance"] = 2
        elif "schnell" in self._model:
            flux_input["output_quality"] = 95
        return flux_input

    async def _run_flux(self, spec: ImageSpec) -> str:
        """One picture: started (retrying while throttled), then waited for. A prediction
        that fails on Replicate's side is tried once more with a new seed."""
        for attempt in range(2):
            prediction = await self._predict(spec if attempt == 0 else _reseeded(spec))
            if prediction.get("status") == "succeeded":
                # flux-schnell answers a list of URLs, the pro models a single URL.
                output = prediction.get("output")
                return output[0] if isinstance(output, list) else output
            logger.warning("FLUX prediction did not succeed: %r %r", prediction.get("status"), prediction.get("error"))
        raise ImageGenerationError(
            "The image service couldn't make one of the pictures. Nothing was saved or charged. Please try again."
        )

    async def _predict(self, spec: ImageSpec) -> dict:
        headers = {"Authorization": f"Bearer {self._api_token}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=90) as client:
            async def start() -> dict:
                response = await client.post(
                    f"https://api.replicate.com/v1/models/{self._model}/predictions",
                    headers={**headers, "Prefer": "wait=55"},
                    json={"input": self._input_for(spec)},
                )
                response.raise_for_status()
                return response.json()

            async with self._starts:
                prediction = await self._with_retries("start", start)

            poll_url = (prediction.get("urls") or {}).get("get")
            if poll_url and not _is_replicate_api(poll_url):
                # The API token only ever goes to Replicate's own API host.
                raise ImageGenerationError(
                    "The image service answered unexpectedly. Nothing was saved or charged. Please try again."
                )
            deadline = time.monotonic() + _POLL_TIMEOUT_SECONDS
            while prediction.get("status") not in ("succeeded", "failed", "canceled"):
                if not poll_url or time.monotonic() >= deadline:
                    break
                await asyncio.sleep(1)

                async def poll() -> dict:
                    poll_response = await client.get(poll_url, headers=headers)
                    poll_response.raise_for_status()
                    return poll_response.json()

                prediction = await self._with_retries("poll", poll)
        return prediction

    async def _download(self, url: str) -> bytes:
        """The finished picture, only from Replicate's delivery hosts, and never more than
        _MAX_DOWNLOAD_BYTES (read as it streams, so a huge answer is cut off early)."""
        if not _is_replicate_delivery(url):
            raise ImageGenerationError(
                "The image service answered unexpectedly. Nothing was saved or charged. Please try again."
            )
        async with httpx.AsyncClient(timeout=60, follow_redirects=False) as client:
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                chunks, total = [], 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > _MAX_DOWNLOAD_BYTES:
                        raise ImageGenerationError(
                            "The image service sent a picture that was too large. Nothing was saved or charged."
                        )
                    chunks.append(chunk)
        return b"".join(chunks)
