from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.providers.common import ImageSpec
import httpx

from app.services.providers.image_generation.base import ImageGenerationError
from app.services.providers.image_generation.replicate_provider import ReplicateFluxImageProvider


def _prediction_response(status: str, output=None):
    response = MagicMock()
    response.raise_for_status = MagicMock()
    response.json = MagicMock(
        return_value={"status": status, "output": output, "urls": {"get": "https://api.replicate.com/v1/predictions/abc"}}
    )
    return response


def _image_bytes_response(data: bytes):
    response = MagicMock()
    response.raise_for_status = MagicMock()
    response.content = data

    async def aiter_bytes():
        yield data

    response.aiter_bytes = aiter_bytes
    return response


def _http_client() -> MagicMock:
    """A fake httpx client. Downloads are streamed (client.stream("GET", url)); the fake
    answers them with whatever `get` is set to return next, so tests set `get` as before."""
    fake_client = MagicMock()

    @asynccontextmanager
    async def stream(method, url, **kwargs):
        yield await fake_client.get(url)

    fake_client.stream = stream
    return fake_client


@pytest.mark.asyncio
async def test_generate_images_from_specs_runs_in_parallel_downloads_and_uploads_to_storage():
    spec_a = ImageSpec(subject="Slide A", medical_context="ctx", visual_concept="v", style="s", composition="c")
    spec_b = ImageSpec(subject="Slide B", medical_context="ctx", visual_concept="v", style="s", composition="c")

    predict_response = _prediction_response("succeeded", output=["https://replicate.delivery/tmp/fake.png"])
    download_response = _image_bytes_response(b"fake-image-bytes")

    fake_client = _http_client()
    fake_client.post = AsyncMock(return_value=predict_response)
    fake_client.get = AsyncMock(return_value=download_response)
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=False)

    fake_storage = MagicMock()
    fake_storage.upload = AsyncMock(side_effect=lambda key, data, content_type=None: f"https://cdn.example/{key}")

    with (
        patch("app.services.providers.image_generation.replicate_provider.httpx.AsyncClient", return_value=fake_client),
        patch("app.services.providers.image_generation.replicate_provider.get_storage_provider", return_value=fake_storage),
    ):
        provider = ReplicateFluxImageProvider(api_token="r8_test")
        urls = await provider.generate_images_from_specs([spec_a, spec_b])

    assert len(urls) == 2
    assert all(u.startswith("https://cdn.example/generated-images/") for u in urls)
    assert fake_client.post.call_count == 2  # one prediction per spec, run independently
    assert fake_storage.upload.call_count == 2
    for call in fake_storage.upload.call_args_list:
        assert call.args[1] == b"fake-image-bytes"
        assert call.kwargs["content_type"] == "image/jpeg" and call.args[0].endswith(".jpg")


@pytest.mark.asyncio
async def test_prompt_sent_to_flux_contains_no_account_or_user_data():
    spec = ImageSpec(
        subject="Blood pressure basics",
        medical_context="Hypertension",
        visual_concept="A calm clinical illustration",
        style="flat illustration",
        composition="centered",
    )
    predict_response = _prediction_response("succeeded", output=["https://replicate.delivery/tmp/fake.png"])
    download_response = _image_bytes_response(b"bytes")

    fake_client = _http_client()
    fake_client.post = AsyncMock(return_value=predict_response)
    fake_client.get = AsyncMock(return_value=download_response)
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=False)

    with (
        patch("app.services.providers.image_generation.replicate_provider.httpx.AsyncClient", return_value=fake_client),
        patch("app.services.providers.image_generation.replicate_provider.get_storage_provider", return_value=MagicMock(upload=AsyncMock(return_value="https://cdn.example/x.png"))),
    ):
        await ReplicateFluxImageProvider(api_token="r8_test").generate_images_from_specs([spec])

    sent_body = fake_client.post.call_args.kwargs["json"]
    prompt_text = sent_body["input"]["prompt"]
    for forbidden in ("email", "@", "user_id", "subscription", "credits", "dr "):
        assert forbidden not in prompt_text.lower()


@pytest.mark.asyncio
async def test_run_flux_polls_until_succeeded_when_initial_response_not_terminal():
    spec = ImageSpec(subject="Slide", medical_context="ctx", visual_concept="v", style="s", composition="c")

    processing = _prediction_response("processing")
    succeeded = _prediction_response("succeeded", output=["https://replicate.delivery/tmp/fake.png"])
    download_response = _image_bytes_response(b"bytes")

    fake_client = _http_client()
    fake_client.post = AsyncMock(return_value=processing)
    fake_client.get = AsyncMock(side_effect=[succeeded, download_response])
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=False)

    with (
        patch("app.services.providers.image_generation.replicate_provider.httpx.AsyncClient", return_value=fake_client),
        patch("app.services.providers.image_generation.replicate_provider.asyncio.sleep", new=AsyncMock()),
        patch(
            "app.services.providers.image_generation.replicate_provider.get_storage_provider",
            return_value=MagicMock(upload=AsyncMock(return_value="https://cdn.example/x.png")),
        ),
    ):
        urls = await ReplicateFluxImageProvider(api_token="r8_test").generate_images_from_specs([spec])

    assert urls == ["https://cdn.example/x.png"]


@pytest.mark.asyncio
async def test_failed_prediction_raises_runtime_error():
    spec = ImageSpec(subject="Slide", medical_context="ctx", visual_concept="v", style="s", composition="c")
    failed = _prediction_response("failed")
    failed.json.return_value["error"] = "model overloaded"

    fake_client = _http_client()
    fake_client.post = AsyncMock(return_value=failed)
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=False)

    with patch("app.services.providers.image_generation.replicate_provider.httpx.AsyncClient", return_value=fake_client):
        provider = ReplicateFluxImageProvider(api_token="r8_test")
        with pytest.raises(ImageGenerationError, match="couldn't make one of the pictures"):
            await provider.generate_images_from_specs([spec])
    # Tried once more with a fresh seed before giving up.
    assert fake_client.post.await_count == 2
    seeds = [c.kwargs["json"]["input"].get("seed") for c in fake_client.post.await_args_list]
    assert seeds[0] is None and seeds[1] is not None


def test_flux_prompt_avoids_text_and_skips_repeated_parts():
    from app.services.providers.image_generation.replicate_provider import _prompt_for_spec

    prompt = _prompt_for_spec(ImageSpec(subject="Heart health", medical_context="Heart health", visual_concept="Heart health",
                                        style="flat illustration", composition="centered"))
    assert prompt.count("Heart health") == 1
    assert "No words, letters or numbers" in prompt and "Do not show: text" in prompt
    assert "Portrait 4:5 frame" in prompt


def test_flux_prompt_for_a_panorama_asks_for_one_seamless_scene():
    from app.services.providers.image_generation.replicate_provider import _prompt_for_spec

    prompt = _prompt_for_spec(ImageSpec(subject="s", medical_context="m", visual_concept="v", style="st", composition="c",
                                        aspect_ratio="21:9", panels=3))
    assert "cut into 3 side-by-side portrait panels" in prompt and "Portrait 4:5" not in prompt
    assert "doctor, white coat" in prompt  # avoided, not asked for


@pytest.mark.asyncio
async def test_flux_renders_the_frame_the_app_chose_with_the_shared_seed():
    spec = ImageSpec(subject="s", medical_context="m", visual_concept="v", style="st", composition="c", aspect_ratio="21:9",
                     panels=4, seed=42)
    fake_client = _http_client()
    fake_client.post = AsyncMock(return_value=_prediction_response("succeeded", output=["https://replicate.delivery/tmp/x.png"]))
    fake_client.get = AsyncMock(return_value=_image_bytes_response(b"png"))
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=False)

    with (
        patch("app.services.providers.image_generation.replicate_provider.httpx.AsyncClient", return_value=fake_client),
        patch("app.services.providers.image_generation.replicate_provider.get_storage_provider",
              return_value=MagicMock(upload=AsyncMock(return_value="https://cdn.example/x.png"))),
    ):
        await ReplicateFluxImageProvider(api_token="r8_test").generate_images_from_specs([spec])

    flux_input = fake_client.post.await_args.kwargs["json"]["input"]
    assert flux_input["aspect_ratio"] == "21:9" and flux_input["output_format"] == "jpg" and flux_input["seed"] == 42
    assert fake_client.post.await_args.args[0].endswith("/models/black-forest-labs/flux-1.1-pro-ultra/predictions")



def _throttled(retry_after: str | None = "3"):
    request = httpx.Request("POST", "https://api.replicate.com/v1/models/x/predictions")
    response = httpx.Response(429, headers={"retry-after": retry_after} if retry_after else {}, request=request, text="throttled")
    failing = MagicMock()
    failing.raise_for_status = MagicMock(side_effect=httpx.HTTPStatusError("429", request=request, response=response))
    return failing


def _client(post_responses, get_response=None):
    fake_client = _http_client()
    fake_client.post = AsyncMock(side_effect=post_responses)
    fake_client.get = AsyncMock(return_value=get_response)
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=False)
    return fake_client


@pytest.mark.asyncio
async def test_a_throttled_start_waits_as_asked_and_retries():
    spec = ImageSpec(subject="Slide", medical_context="ctx", visual_concept="v", style="s", composition="c")
    ok = _prediction_response("succeeded", output="https://replicate.delivery/tmp/a.jpg")
    fake_client = _client([_throttled("3"), _throttled(None), ok], get_response=_image_bytes_response(b"jpg"))
    sleep = AsyncMock()
    with patch("app.services.providers.image_generation.replicate_provider.httpx.AsyncClient", return_value=fake_client),             patch("app.services.providers.image_generation.replicate_provider.asyncio.sleep", new=sleep):
        [image] = await ReplicateFluxImageProvider(api_token="r8_test").render_images([spec])

    assert image.data == b"jpg" and fake_client.post.await_count == 3
    waits = [c.args[0] for c in sleep.await_args_list]
    assert 3 <= waits[0] <= 4.1  # Replicate's own Retry-After
    assert 2 <= waits[1] <= 3.1  # then exponential backoff


@pytest.mark.asyncio
async def test_a_service_that_stays_busy_is_a_clear_error():
    spec = ImageSpec(subject="Slide", medical_context="ctx", visual_concept="v", style="s", composition="c")
    fake_client = _client([_throttled("20") for _ in range(10)])
    with patch("app.services.providers.image_generation.replicate_provider.httpx.AsyncClient", return_value=fake_client),             patch("app.services.providers.image_generation.replicate_provider.asyncio.sleep", new=AsyncMock()):
        with pytest.raises(ImageGenerationError, match="busy right now"):
            await ReplicateFluxImageProvider(api_token="r8_test").render_images([spec])


@pytest.mark.asyncio
async def test_a_refused_request_fails_at_once():
    spec = ImageSpec(subject="Slide", medical_context="ctx", visual_concept="v", style="s", composition="c")
    request = httpx.Request("POST", "https://api.replicate.com/x")
    refused = MagicMock()
    refused.raise_for_status = MagicMock(side_effect=httpx.HTTPStatusError(
        "422", request=request, response=httpx.Response(422, request=request, text="bad input")))
    fake_client = _client([refused])
    with patch("app.services.providers.image_generation.replicate_provider.httpx.AsyncClient", return_value=fake_client):
        with pytest.raises(ImageGenerationError, match="refused"):
            await ReplicateFluxImageProvider(api_token="r8_test").render_images([spec])
    assert fake_client.post.await_count == 1
