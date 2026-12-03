import asyncio
from collections.abc import Collection, Sequence

from app.models.enums import AssetKey, ContentType
from app.services.carousel_generation import CarouselDraft, slides_content, template_draft
from app.services.carousel_templates import CarouselTemplate
from app.services.providers.common import DEFAULT_CAROUSEL_SLIDES, DEFAULT_VIDEO_SECONDS, ReferenceImage
from app.services.providers.content_generation.base import ALL_ASSETS, ContentGenerationProvider
from app.services.providers.image_generation.base import ImageGenerationProvider

# What each content type generates. A single type makes only its own assets (plus the
# caption it is posted with). "All" makes everything except the standalone Images set,
# which is left out for now: the carousel's own backgrounds are its pictures.
ASSETS_BY_CONTENT_TYPE: dict[ContentType, tuple[AssetKey, ...]] = {
    ContentType.CAROUSEL: (AssetKey.CAROUSEL, AssetKey.CAPTION),
    ContentType.SINGLE_POST: (AssetKey.POST, AssetKey.CAPTION),
    ContentType.REEL_CONTENT: (AssetKey.REEL, AssetKey.CAPTION),
    ContentType.VIDEO_SCRIPT: (AssetKey.SCRIPT, AssetKey.CAPTION),
    ContentType.IMAGES: (AssetKey.IMAGES,),
    ContentType.ALL: (AssetKey.CAROUSEL, AssetKey.REEL, AssetKey.SCRIPT, AssetKey.CAPTION, AssetKey.POST),
}


# The order assets are made and shown in, whichever content types brought them.
ASSET_ORDER = (AssetKey.CAROUSEL, AssetKey.REEL, AssetKey.SCRIPT, AssetKey.CAPTION, AssetKey.POST, AssetKey.IMAGES)


def assets_for(content_type: ContentType) -> tuple[AssetKey, ...]:
    return ASSETS_BY_CONTENT_TYPE[content_type]


def assets_for_types(content_types: Sequence[ContentType]) -> tuple[AssetKey, ...]:
    """Every asset the chosen content types make, each once (one caption for all of them)."""
    keys = {key for t in content_types for key in ASSETS_BY_CONTENT_TYPE[t]}
    return tuple(key for key in ASSET_ORDER if key in keys)


def content_types_label(content_types: Sequence[ContentType]) -> str:
    """The chosen types in words for the content model, e.g. "Carousel and Reel content"."""
    names = [t.value for t in content_types]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" and {names[-1]}"


async def generate_project_content(
    content_provider: ContentGenerationProvider,
    image_provider: ImageGenerationProvider,
    topic: str,
    content_type: str,
    audience: str,
    tone: str,
    language: str,
    reference_images: Sequence[ReferenceImage] = (),
    background: str = "",
    parts: Collection[AssetKey] = ALL_ASSETS,
    carousel_template: CarouselTemplate | None = None,
    video_seconds: int = DEFAULT_VIDEO_SECONDS,
    slide_count: int = DEFAULT_CAROUSEL_SLIDES,
    carousel_backgrounds: bool = True,
) -> tuple[dict[AssetKey, dict], CarouselDraft | None]:
    """Exactly one content-generation call for the whole project (the text and every image
    spec its assets need), then the images in parallel - never a separate text-model call
    per asset. Only `parts` are generated and returned.

    Returns (content by asset, carousel draft). The carousel's content holds only its
    slides: its background panoramas come back in the draft, for attach_backgrounds to
    file in the project's studio library and lay behind the slides."""
    parts = set(parts)
    package = await content_provider.generate_content_package(
        topic, content_type, audience, tone, language, reference_images=reference_images,
        background=background, parts=parts, carousel_template=carousel_template, video_seconds=video_seconds,
        slide_count=slide_count,
    )

    post_specs = [package.post_image_spec] if AssetKey.POST in parts and package.post_image_spec else []
    url_specs = [*package.generic_image_specs, *post_specs]
    # carousel_backgrounds=False: an uploaded design goes behind the slides instead.
    panoramas = package.carousel_image_specs if AssetKey.CAROUSEL in parts and carousel_backgrounds else []

    async def no_urls() -> list[str]:
        return []

    async def no_renders() -> list:
        return []

    urls, rendered = await asyncio.gather(
        image_provider.generate_images_from_specs(url_specs) if url_specs else no_urls(),
        image_provider.render_images(panoramas) if panoramas else no_renders(),
    )
    n_generic = len(package.generic_image_specs)

    content_by_key = {
        AssetKey.CAROUSEL: lambda: {
            "slides": package.carousel_template_slides if carousel_template else slides_content(package.carousel_slides)
        },
        AssetKey.IMAGES: lambda: {"urls": urls[:n_generic]},
        AssetKey.REEL: lambda: package.reel_script,
        AssetKey.SCRIPT: lambda: package.video_script,
        AssetKey.CAPTION: lambda: {"caption": package.caption, "hashtags": package.hashtags},
        AssetKey.POST: lambda: {"urls": urls[n_generic:], "heading": package.post_heading, "body": package.post_body},
    }
    content = {key: build() for key, build in content_by_key.items() if key in parts}
    draft = None
    if AssetKey.CAROUSEL in content:
        slides = content.pop(AssetKey.CAROUSEL)["slides"]
        # A template's pictures go in its picture boxes; a plain carousel's are backgrounds.
        draft = template_draft(carousel_template, slides, rendered) if carousel_template else CarouselDraft(
            slides=slides, backgrounds=list(rendered)
        )
    return content, draft
