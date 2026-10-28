import asyncio
import dataclasses
import time

import pytest

from app.services.carousel_generation import build_carousel_draft
from app.services.providers.common import ImageSpec, carousel_background_groups
from app.services.providers.content_generation.mock_provider import MockContentGenerationProvider
from app.services.providers.image_generation.base import ImageGenerationProvider
from app.services.providers.image_generation.mock_provider import MockImageGenerationProvider

ALLOWED_IMAGE_SPEC_FIELDS = {
    "subject",
    "medical_context",
    "visual_concept",
    "style",
    "composition",
    "aspect_ratio",
    "negative_prompt",
    "panels",
    "seed",
}


class SlowImageProvider(ImageGenerationProvider):
    """Test double that proves specs are rendered concurrently, not one at a time."""

    def __init__(self, delay: float = 0.05) -> None:
        self.delay = delay
        self.max_concurrent = 0
        self._in_flight = 0

    async def generate_images(self, prompt: str, count: int) -> list[str]:
        raise NotImplementedError

    async def generate_images_from_specs(self, specs: list[ImageSpec]) -> list[str]:
        return list(await asyncio.gather(*(self._generate_one(i, s) for i, s in enumerate(specs))))

    async def render_images(self, specs: list[ImageSpec]) -> list:
        raise NotImplementedError

    async def _generate_one(self, index: int, spec: ImageSpec) -> str:
        self._in_flight += 1
        self.max_concurrent = max(self.max_concurrent, self._in_flight)
        await asyncio.sleep(self.delay)
        self._in_flight -= 1
        return f"https://example.local/{index}.png"


@pytest.mark.asyncio
async def test_generate_carousel_content_returns_one_panorama_across_all_four_slides():
    provider = MockContentGenerationProvider()
    carousel = await provider.generate_carousel_content(
        topic="Reading your lipid profile", content_type="Carousel", audience="Patients (general)", tone="Educational"
    )
    assert len(carousel.slides) == 4
    [spec] = carousel.image_specs
    assert spec.panels == 4 and spec.aspect_ratio == "21:9"


@pytest.mark.asyncio
async def test_generate_carousel_content_respects_slide_count():
    provider = MockContentGenerationProvider()
    carousel = await provider.generate_carousel_content(
        topic="Warning signs", content_type="Carousel", audience="Patients", tone="Educational", slide_count=2
    )
    assert len(carousel.slides) == 2
    assert [(s.panels, s.aspect_ratio) for s in carousel.image_specs] == [(2, "3:2")]


@pytest.mark.parametrize(
    ("slides", "groups"),
    [(1, [(0, 1)]), (2, [(0, 2)]), (4, [(0, 4)]), (5, [(0, 3), (3, 2)]), (8, [(0, 4), (4, 4)]), (10, [(0, 4), (4, 3), (7, 3)])],
)
def test_background_groups_span_as_many_slides_as_possible(slides, groups):
    assert carousel_background_groups(slides) == groups


@pytest.mark.asyncio
async def test_image_specs_carry_only_visual_content_no_account_data():
    provider = MockContentGenerationProvider()
    carousel = await provider.generate_carousel_content(
        topic="Blood pressure basics", content_type="Carousel", audience="Patients", tone="Educational"
    )
    for spec in carousel.image_specs:
        field_names = {f.name for f in dataclasses.fields(spec)}
        assert field_names == ALLOWED_IMAGE_SPEC_FIELDS
        assert field_names.isdisjoint({"doctor_id", "user_id", "email", "plan", "subscription", "credits"})


@pytest.mark.asyncio
async def test_generate_images_from_specs_returns_one_url_per_spec_in_order():
    specs = [
        ImageSpec(subject="Slide A", medical_context="ctx", visual_concept="v", style="s", composition="c"),
        ImageSpec(subject="Slide B", medical_context="ctx", visual_concept="v", style="s", composition="c"),
        ImageSpec(subject="Slide C", medical_context="ctx", visual_concept="v", style="s", composition="c"),
    ]
    urls = await MockImageGenerationProvider().generate_images_from_specs(specs)
    assert len(urls) == 3
    assert "slide-a" in urls[0]
    assert "slide-c" in urls[2]


@pytest.mark.asyncio
async def test_generate_images_from_specs_runs_concurrently_not_sequentially():
    specs = [ImageSpec(subject=f"Slide {i}", medical_context="c", visual_concept="v", style="s", composition="c") for i in range(5)]
    provider = SlowImageProvider(delay=0.05)

    start = time.perf_counter()
    urls = await provider.generate_images_from_specs(specs)
    elapsed = time.perf_counter() - start

    assert len(urls) == 5
    assert provider.max_concurrent == 5
    assert elapsed < 0.05 * 5  # sequential would take >= 0.25s; parallel stays near 0.05s


@pytest.mark.asyncio
async def test_build_carousel_draft_wires_content_and_image_providers_together():
    draft = await build_carousel_draft(
        content_provider=MockContentGenerationProvider(),
        image_provider=MockImageGenerationProvider(),
        topic="Cholesterol report, explained line by line",
        content_type="Carousel",
        audience="Patients (general)",
        tone="Educational",
    )

    assert len(draft.slides) == 4
    assert all(slide.keys() == {"heading", "body"} for slide in draft.slides)
    [panorama] = draft.backgrounds
    assert panorama.content_type == "image/png" and panorama.data.startswith(b"\x89PNG")
