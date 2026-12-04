"""Template designs the admin uploads from the admin panel: a PDF (one page per slide, as
Canva, Figma and Photoshop export) or a single PNG/JPG for every slide.

Each page is turned into a 1080px-wide JPEG and kept in storage under the template. A
carousel made with the template gets a copy of the pages as its own studio images (so
regenerating or deleting the project never touches the template's files) and lays page 1
behind its cover and the other pages, in turn, behind the rest of its slides. The words
are drawn on top, where they go on any slide with a background photo.
"""

import asyncio
import io
import logging
import uuid
from collections.abc import Sequence

from PIL import Image, UnidentifiedImageError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.project import ContentProject, ProjectStudioImage
from app.models.template import Template
from app.schemas.studio import MAX_SLIDES
from app.services.providers.storage.registry import get_storage_provider

logger = logging.getLogger(__name__)

MAX_DESIGN_BYTES = 25 * 1024 * 1024
MAX_DESIGN_PAGES = MAX_SLIDES
PAGE_WIDTH = 1080
"""Pages are stored at Instagram's width; a 4:5 page becomes 1080x1350."""
MAX_ASPECT = 3.0
"""A page more than three times as tall as wide (or wide as tall) can't sit behind a slide."""
DESIGN_BACKGROUND_OVERLAY = 0
"""No tint over the admin's design: the canvas still puts a soft panel behind the words."""


class DesignError(ValueError):
    """The upload can't be used as a design; the message says why, for the admin."""


def _jpeg(image: Image.Image) -> bytes:
    if image.width > PAGE_WIDTH:
        image = image.resize((PAGE_WIDTH, round(image.height * PAGE_WIDTH / image.width)), Image.Resampling.LANCZOS)
    if image.mode != "RGB":
        # Transparent areas become white, as they look in the design tools.
        background = Image.new("RGB", image.size, "white")
        background.paste(image, mask=image.getchannel("A") if "A" in image.getbands() else None)
        image = background
    out = io.BytesIO()
    image.save(out, "JPEG", quality=88, optimize=True)
    return out.getvalue()


def _check_shape(width: float, height: float, page: int | None = None) -> None:
    where = f"Page {page}" if page else "The image"
    if width <= 0 or height <= 0 or max(width / height, height / width) > MAX_ASPECT:
        raise DesignError(f"{where} is too long and thin for a slide. Use portrait 4:5 pages, such as 1080x1350.")


def _pdf_pages(data: bytes) -> list[bytes]:
    import pypdfium2 as pdfium  # imported here: only design uploads need it

    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        raise DesignError("This PDF can't be opened. It may be damaged or password protected; export it again without a password.") from exc
    try:
        if len(pdf) == 0:
            raise DesignError("This PDF has no pages.")
        if len(pdf) > MAX_DESIGN_PAGES:
            raise DesignError(f"This PDF has {len(pdf)} pages. A carousel has at most {MAX_DESIGN_PAGES} slides, so use {MAX_DESIGN_PAGES} pages or fewer.")
        pages = []
        for number in range(len(pdf)):
            page = pdf[number]
            width, height = page.get_size()
            _check_shape(width, height, number + 1)
            image = page.render(scale=PAGE_WIDTH / width).to_pil()
            pages.append(_jpeg(image))
        return pages
    finally:
        pdf.close()


def _image_page(data: bytes) -> list[bytes]:
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise DesignError("This image can't be opened. Upload a PDF, PNG or JPG.") from exc
    _check_shape(image.width, image.height)
    return [_jpeg(image)]


def design_pages(data: bytes) -> list[bytes]:
    """The upload's pages as JPEGs, in order. Raises DesignError when it can't be used.
    CPU-bound: call it in a thread."""
    if not data:
        raise DesignError("The file is empty.")
    if len(data) > MAX_DESIGN_BYTES:
        raise DesignError(f"The file is larger than {MAX_DESIGN_BYTES // (1024 * 1024)} MB. Export it at a lower resolution.")
    if data[:5] == b"%PDF-":
        return _pdf_pages(data)
    if data[:8] == b"\x89PNG\r\n\x1a\n" or data[:3] == b"\xff\xd8\xff":
        return _image_page(data)
    raise DesignError("Upload the design as a PDF (one page per slide), PNG or JPG.")


async def save_design(template: Template, data: bytes) -> list[str]:
    """Converts and stores the upload as the template's design. Returns the storage keys of
    the pages it replaced, for the caller to delete once committed."""
    pages = await asyncio.to_thread(design_pages, data)
    storage = get_storage_provider()
    batch = uuid.uuid4().hex[:12]
    keys = [f"template-designs/{template.id}/{batch}-p{n}.jpg" for n in range(1, len(pages) + 1)]
    await asyncio.gather(*(storage.upload(key, page, content_type="image/jpeg") for key, page in zip(keys, pages)))
    replaced = list(template.design_pages or [])
    template.design_pages = keys
    return replaced


def design_urls(template: Template) -> list[str]:
    """The design's pages as URLs a client can load now."""
    storage = get_storage_provider()
    return [storage.get_display_url(key) for key in template.design_pages or []]


def page_for_slide(slide: int, page_count: int) -> int:
    """Page 1 goes behind the cover; the other pages take turns behind the rest."""
    if page_count <= 1 or slide == 0:
        return 0
    return 1 + (slide - 1) % (page_count - 1)


async def attach_design(
    db: AsyncSession, project: ContentProject, design: Sequence[str], slide_count: int
) -> list[dict | None]:
    """Copies the design's pages into the project's studio library and returns, per slide,
    the background_image that lays its page behind it. A page missing from storage leaves
    its slides without a background rather than failing the generation."""
    storage = get_storage_provider()
    needed = sorted({page_for_slide(i, len(design)) for i in range(slide_count)})
    rows: dict[int, ProjectStudioImage] = {}
    for page in needed:
        try:
            data = await storage.read(design[page])
        except FileNotFoundError:
            logger.warning("Design page %s of project %s's template is missing from storage", design[page], project.id)
            continue
        key = f"studio-backgrounds/{project.doctor_id}/{project.id}/design-{uuid.uuid4().hex}.jpg"
        await storage.upload(key, data, content_type="image/jpeg")
        row = ProjectStudioImage(
            doctor_id=project.doctor_id, storage_key=key, content_type="image/jpeg", size_bytes=len(data),
            original_filename=f"Template design, page {page + 1}", generated=True,
        )
        project.studio_images.append(row)
        rows[page] = row
    await db.flush()

    layout: list[dict | None] = []
    for i in range(slide_count):
        row = rows.get(page_for_slide(i, len(design)))
        layout.append(
            {"image_id": row.id, "overlay": DESIGN_BACKGROUND_OVERLAY, "tone": "dark", "span": 1, "part": 0} if row else None
        )
    return layout
