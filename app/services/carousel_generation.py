import asyncio
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import AssetKey
from app.models.project import ContentProject, ProjectStudioImage
from app.services.carousel_templates import CarouselTemplate, slide_image_ids
from app.services.providers.common import (
    DEFAULT_CAROUSEL_SLIDES,
    CarouselSlide,
    ReferenceImage,
    RenderedImage,
    carousel_background_groups,
)
from app.services.providers.content_generation.base import ContentGenerationProvider
from app.services.providers.image_generation.base import ImageGenerationProvider
from app.services.providers.storage.registry import get_storage_provider

GENERATED_BACKGROUND_OVERLAY = 35
"""Dark tint over an AI background. The canvas also puts a dark panel behind the words
whenever a slide has a photo, so the text reads on any picture."""


@dataclass
class CarouselDraft:
    """A generated carousel before it is saved: slide copy plus its rendered panoramas,
    which attach_backgrounds files in the project's studio library."""

    slides: list[dict] = field(default_factory=list)
    backgrounds: list[RenderedImage] = field(default_factory=list)
    pictures: list[tuple[int, RenderedImage]] = field(default_factory=list)
    """A designed template's pictures: (slide index, image) for each picture box."""


def slides_content(slides: Sequence[CarouselSlide]) -> list[dict]:
    return [{"heading": slide.heading, "body": slide.body} for slide in slides]


async def build_carousel_draft(
    content_provider: ContentGenerationProvider,
    image_provider: ImageGenerationProvider,
    topic: str,
    content_type: str,
    audience: str,
    tone: str,
    reference_images: Sequence[ReferenceImage] = (),
    language: str = "English",
    background: str = "",
    template: CarouselTemplate | None = None,
    slide_count: int = DEFAULT_CAROUSEL_SLIDES,
    backgrounds: bool = True,
) -> CarouselDraft:
    """One text-model call for the slide copy and the background panorama specs, then one
    parallel image-provider call for the panoramas - never a text-model round trip per slide.
    A designed template's carousel has no backgrounds: its pictures go in its picture boxes."""
    if template is not None:
        made = await content_provider.generate_template_carousel(
            topic, template, audience, tone, language=language, reference_images=reference_images, background=background,
        )
        return template_draft(template, made.slides, await image_provider.render_images(made.image_specs) if made.image_specs else [])
    carousel = await content_provider.generate_carousel_content(
        topic, content_type, audience, tone, slide_count=slide_count, reference_images=reference_images, language=language,
        background=background,
    )
    # backgrounds=False: an uploaded design goes behind the slides, so no AI panoramas are paid for.
    rendered = await image_provider.render_images(carousel.image_specs) if carousel.image_specs and backgrounds else []
    return CarouselDraft(slides=slides_content(carousel.slides), backgrounds=rendered)


async def store_backgrounds(
    db: AsyncSession, project: ContentProject, backgrounds: Sequence[RenderedImage], slide_count: int
) -> list[dict | None]:
    """Stores each panorama as a generated studio image of the project. Returns, per slide,
    the background_image that lays its panorama behind it (part 0 at the left end), or None
    for a slide no panorama reached."""
    storage = get_storage_provider()
    groups = carousel_background_groups(slide_count)
    rows: list[ProjectStudioImage] = []
    keys = [
        f"studio-backgrounds/{project.doctor_id}/{project.id}/ai-{uuid.uuid4().hex}.{image.extension}"
        for image in backgrounds[: len(groups)]
    ]
    await asyncio.gather(*(
        storage.upload(key, image.data, content_type=image.content_type) for key, image in zip(keys, backgrounds)
    ))
    for key, image in zip(keys, backgrounds):
        row = ProjectStudioImage(
            doctor_id=project.doctor_id, storage_key=key, content_type=image.content_type,
            size_bytes=len(image.data), original_filename="AI background", generated=True,
        )
        project.studio_images.append(row)
        rows.append(row)
    await db.flush()

    layout: list[dict | None] = [None] * slide_count
    for (start, span), row in zip(groups, rows):
        for part in range(span):
            layout[start + part] = {
                "image_id": row.id, "overlay": GENERATED_BACKGROUND_OVERLAY, "tone": "dark", "span": span, "part": part,
            }
    return layout


def with_backgrounds(slides: Sequence[dict], layout: Sequence[dict | None]) -> list[dict]:
    """New slide dicts with `layout`'s backgrounds behind them; `None` (or a slide past the
    end of `layout`) clears that slide's background. Text, position and style stay."""
    out = []
    for i, slide in enumerate(slides):
        slide = {k: v for k, v in slide.items() if k != "background_image"}
        if i < len(layout) and layout[i] is not None:
            slide["background_image"] = dict(layout[i])
        out.append(slide)
    return out


def template_draft(template: CarouselTemplate, slides: list[dict], rendered: Sequence[RenderedImage]) -> CarouselDraft:
    """A template carousel's draft: its slides, and each rendered picture with its slide."""
    return CarouselDraft(
        slides=slides, pictures=[(i, image) for (i, _), image in zip(template.image_slots, rendered)],
    )


async def store_picture(db: AsyncSession, project: ContentProject, image: RenderedImage) -> ProjectStudioImage:
    """Files one generated picture of a template slide in the project's studio library."""
    key = f"studio-backgrounds/{project.doctor_id}/{project.id}/pic-{uuid.uuid4().hex}.{image.extension}"
    await get_storage_provider().upload(key, image.data, content_type=image.content_type)
    row = ProjectStudioImage(
        doctor_id=project.doctor_id, storage_key=key, content_type=image.content_type,
        size_bytes=len(image.data), original_filename="AI picture", generated=True,
    )
    project.studio_images.append(row)
    await db.flush()
    return row


async def attach_backgrounds(db: AsyncSession, project: ContentProject, draft: CarouselDraft) -> dict:
    """Files the draft's panoramas in the studio library and lays them behind its slides,
    and puts a template's pictures in their boxes. Returns the carousel asset's content.
    A carousel made with an uploaded design gets the design's pages behind it instead."""
    from app.services.template_designs import attach_design  # avoids an import cycle

    if project.template_design:
        pages = [(slide.get("design") or {}).get("page") for slide in draft.slides]
        layout = await attach_design(db, project, project.template_design, len(draft.slides), pages)
    else:
        layout = await store_backgrounds(db, project, draft.backgrounds, len(draft.slides))
    slides = with_backgrounds(draft.slides, layout)
    for index, image in draft.pictures:
        row = await store_picture(db, project, image)
        if index < len(slides) and isinstance(slides[index].get("template"), dict):
            slides[index]["template"] = {**slides[index]["template"], "image": {"image_id": row.id}}
    return {"slides": slides}


async def render_carousel_backgrounds(
    content_provider: ContentGenerationProvider,
    image_provider: ImageGenerationProvider,
    project: ContentProject,
    slides: Sequence[dict],
    reference_images: Sequence[ReferenceImage] = (),
) -> list[RenderedImage]:
    """Fresh background panoramas for slides whose words stay as they are: one small
    text-model call for the specs, then one parallel image batch."""
    specs = await content_provider.generate_carousel_background_specs(
        project.topic,
        [CarouselSlide(heading=s.get("heading", ""), body=s.get("body", "")) for s in slides],
        project.audience, project.tone, reference_images=reference_images,
    )
    return await image_provider.render_images(specs) if specs else []


def carousel_content(previous: dict | None, slides: list[dict]) -> dict:
    """The carousel asset's content for new `slides`. When they drop every photo (the brand
    gradient instead), the backgrounds they had are kept under "saved_backgrounds", so
    switching back to images shows the same pictures again without generating new ones."""
    previous = previous or {}
    if any(s.get("background_image") for s in slides):
        return {"slides": slides}
    had = [s.get("background_image") for s in previous.get("slides") or []]
    saved = had if any(had) else previous.get("saved_backgrounds")
    return {"slides": slides, "saved_backgrounds": saved} if saved and any(saved) else {"slides": slides}


def saved_backgrounds(project: ContentProject, content: dict | None) -> list[dict | None]:
    """The per-slide backgrounds kept by carousel_content, minus any picture no longer in
    the project's library. Empty when there is nothing to bring back."""
    known = {row.id for row in project.studio_images}
    layout = [b if b and b.get("image_id") in known else None for b in (content or {}).get("saved_backgrounds") or []]
    return layout if any(layout) else []


def prune_generated_backgrounds(project: ContentProject, keep: Collection[int] = ()) -> list[str]:
    """Drops the project's AI backgrounds that no saved slide uses any more (after the
    carousel is regenerated), except the ids in `keep` (e.g. ones an unsaved studio draft
    shows) and the ones kept to switch back to. Returns their storage keys, to delete once
    committed."""
    carousel = next((a for a in project.assets if a.key == AssetKey.CAROUSEL), None)
    content = (carousel.content if carousel else None) or {}
    slide_sets = [content.get("slides", [])] + [v.slides or [] for v in project.language_variants]
    used = {i for slides in slide_sets for s in slides for i in slide_image_ids(s)} | set(keep)
    used |= {(b or {}).get("image_id") for b in content.get("saved_backgrounds") or []}
    stale = [row for row in project.studio_images if row.generated and row.id not in used]
    for row in stale:
        project.studio_images.remove(row)
    return [row.storage_key for row in stale]
