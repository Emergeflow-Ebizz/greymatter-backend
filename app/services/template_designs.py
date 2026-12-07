"""Template designs the admin uploads from the admin panel: a PDF (one page per slide, as
Canva, Figma and Photoshop export) or a single PNG/JPG for every slide.

Each page is turned into a 1080px-wide JPEG and kept in storage under the template. A
carousel made with the template gets a copy of the pages as its own studio images (so
regenerating or deleting the project never touches the template's files) and lays page 1
behind its cover and the other pages, in turn, behind the rest of its slides. The words
are drawn on top, where they go on any slide with a background photo.

A PDF's sample text becomes placeholders (app/services/design_placeholders.py): the pages
are kept as designed (the previews doctors pick from) and drawn again without that text
(design_pages, the slide backgrounds). The content model then writes each placeholder for
the carousel's topic, and the web app draws the words in their boxes. The carousel opens
on page 1, closes on the last page and takes the pages between in turn.
"""

import asyncio
import copy
import io
import logging
import re
import uuid
from collections.abc import Sequence

from PIL import Image, UnidentifiedImageError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.doctor import Doctor
from app.models.project import ContentProject, ProjectStudioImage
from app.models.template import Template
from app.schemas.studio import MAX_SLIDES
from app.services import design_placeholders as placeholders
from app.services.carousel_templates import CarouselTemplate, SlideLayout, Text, get_template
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


async def _upload_pages(prefix: str, pages: Sequence[bytes]) -> list[str]:
    storage = get_storage_provider()
    keys = [f"{prefix}{n}.jpg" for n in range(1, len(pages) + 1)]
    await asyncio.gather(*(storage.upload(key, page, content_type="image/jpeg") for key, page in zip(keys, pages)))
    return keys


def _stored_keys(template: Template) -> list[str]:
    """Every file the template's design keeps in storage."""
    spec = template.design_spec or {}
    keys = list(template.design_pages or []) + list(spec.get("previews") or [])
    return keys + ([spec["source"]] if spec.get("source") else [])


def _detect(data: bytes) -> tuple[list[list[dict]], tuple[float, float]] | None:
    try:
        found, size = placeholders.detect(data)
    except Exception:
        # The design still works without placeholders, as an image behind the words.
        logger.warning("Couldn't read the text of an uploaded design", exc_info=True)
        return None
    return (found, size) if placeholders.has_content(found) else None


async def save_design(template: Template, data: bytes) -> list[str]:
    """Converts and stores the upload as the template's design. Returns the storage keys of
    the files it replaced, for the caller to delete once committed."""
    pages = await asyncio.to_thread(design_pages, data)
    batch = uuid.uuid4().hex[:12]
    prefix = f"template-designs/{template.id}/{batch}"
    replaced = _stored_keys(template)
    found = await asyncio.to_thread(_detect, data) if data[:5] == b"%PDF-" else None
    if found is None:
        template.design_pages = await _upload_pages(f"{prefix}-p", pages)
        template.design_spec = None
        return replaced

    spec_pages, size = found
    backgrounds = await asyncio.to_thread(placeholders.render, data, spec_pages)
    source = f"{prefix}-source.pdf"
    await get_storage_provider().upload(source, data, content_type="application/pdf")
    previews = await _upload_pages(f"{prefix}-p", pages)
    template.design_pages = await _upload_pages(f"{prefix}-bg{uuid.uuid4().hex[:6]}-", backgrounds)
    template.design_spec = {"source": source, "previews": previews, "size": [round(size[0], 2), round(size[1], 2)], "pages": spec_pages}
    return replaced


class PlaceholderError(ValueError):
    """An admin's placeholder change can't be applied; the message says why."""


_EDITABLE = {
    "role": str, "name": str, "hint": str, "max_chars": int, "source": (str, type(None)), "font": str, "weight": int,
    "italic": bool, "size": float, "line_height": float, "color": str, "align": str, "uppercase": bool,
    "remove_decorations": bool, "x": float, "y": float, "w": float, "h": float, "angle": float,
}


def _apply_edit(p: dict, edit: dict) -> None:
    from app.schemas.studio import STUDIO_FONTS

    for key, value in edit.items():
        if key in ("id", "page"):
            continue
        if key not in _EDITABLE:
            raise PlaceholderError(f"{key} can't be changed.")
        kind = _EDITABLE[key]
        if kind is float and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
            raise PlaceholderError(f"{key} has the wrong type.")
        if key == "role" and value not in placeholders.ROLES:
            raise PlaceholderError(f"role must be one of {', '.join(placeholders.ROLES)}.")
        if key == "source" and value is not None and value not in placeholders.BRAND_SOURCES:
            raise PlaceholderError(f"source must be one of {', '.join(placeholders.BRAND_SOURCES)}.")
        if key == "name" and not re.fullmatch(r"[a-z][a-z0-9_]{0,23}", value):
            raise PlaceholderError("name must be lower case letters, digits and _ (a field name such as title or body).")
        if key == "hint" and len(value) > 300:
            raise PlaceholderError("hint must be under 300 characters.")
        if key == "max_chars" and not 1 <= value <= 400:
            raise PlaceholderError("max_chars must be between 1 and 400.")
        if key == "font" and value not in STUDIO_FONTS:
            raise PlaceholderError("font must be one of the studio's fonts.")
        if key == "weight" and value not in range(100, 1000, 100):
            raise PlaceholderError("weight must be 100 to 900, in hundreds.")
        if key == "color" and not re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
            raise PlaceholderError("color must be #RRGGBB.")
        if key == "align" and value not in placeholders.ALIGNS:
            raise PlaceholderError("align must be left, center or right.")
        if key in ("x", "y", "w", "h") and not -0.5 <= value <= 1.5:
            raise PlaceholderError(f"{key} is a fraction of the page, between 0 and 1.")
        if key == "size" and not 0.005 <= value <= 0.4:
            raise PlaceholderError("size is a fraction of the page width (0.005 to 0.4).")
        if key == "line_height" and not 0.6 <= value <= 3:
            raise PlaceholderError("line_height must be between 0.6 and 3.")
        if key == "angle" and not -180 <= value <= 180:
            raise PlaceholderError("angle must be between -180 and 180.")
        p[key] = value.upper() if key == "color" else value


async def update_placeholders(template: Template, edits: Sequence[dict]) -> list[str]:
    """Applies the admin's changes (each {"id": ..., field: value}) and draws the slide
    backgrounds again, since a role decides what stays in them. Returns the replaced
    backgrounds' storage keys, for the caller to delete once committed."""
    spec = template.design_spec
    if not spec or not spec.get("pages"):
        raise PlaceholderError("This template's design has no placeholders. Upload the design as a PDF with its sample text.")
    pages = copy.deepcopy(spec["pages"])
    by_id = {p["id"]: p for page in pages for p in page}
    for edit in edits:
        p = by_id.get(edit.get("id"))
        if p is None:
            raise PlaceholderError(f"There's no placeholder {edit.get('id')!r}.")
        _apply_edit(p, edit)
        if p["role"] == "brand" and not p.get("source"):
            p["source"] = "clinic_name"
    for page in pages:
        names = [p["name"] for p in page if p["role"] == "content"]
        if len(names) != len(set(names)):
            raise PlaceholderError("Two content placeholders on one page have the same name.")
    if not placeholders.has_content(pages):
        raise PlaceholderError("Keep at least one content placeholder, for the doctor's words.")

    data = await get_storage_provider().read(spec["source"])
    backgrounds = await asyncio.to_thread(placeholders.render, data, pages)
    replaced = list(template.design_pages or [])
    prefix = f"template-designs/{template.id}/{uuid.uuid4().hex[:12]}-bg"
    template.design_pages = await _upload_pages(f"{prefix}-", backgrounds)
    template.design_spec = {**spec, "pages": pages}
    return replaced


def placeholder_pages(template: Template) -> list[list[dict]] | None:
    """The design's placeholders, when it has any the doctor's words go in."""
    pages = (template.design_spec or {}).get("pages")
    return pages if not template.layout and placeholders.has_content(pages) else None


def design_urls(template: Template) -> list[str]:
    """The design's pages as URLs a client can load now, as designed (with their sample
    text): what doctors pick from."""
    storage = get_storage_provider()
    keys = (template.design_spec or {}).get("previews") or template.design_pages or []
    return [storage.get_display_url(key) for key in keys]


def background_urls(template: Template) -> list[str]:
    """The slide backgrounds: the pages without their placeholders' text."""
    storage = get_storage_provider()
    return [storage.get_display_url(key) for key in template.design_pages or []]


# --- A design's carousel ------------------------------------------------------------------

def brand_values(doctor: Doctor | None) -> dict[str, str]:
    if doctor is None:
        return {}
    return {
        "doctor_name": doctor.name or "",
        "clinic_name": doctor.clinic_name or doctor.name or "",
        "phone": doctor.reception_phone or doctor.phone or "",
        "clinic_address": doctor.clinic_address or "",
    }


def _purpose(page: int, pages: int) -> str:
    if page == 0:
        return "Cover: the hook that makes the reader swipe, in the design's cover shape."
    if page == pages - 1 and pages > 1:
        return "Closing: ends the carousel the way the design's sample does (a question to the reader, a takeaway or a call to action)."
    return "One point of the topic, in the same shape as the design's sample on this page."


def _aspect(template: Template) -> float:
    width, height = (template.design_spec or {}).get("size") or (4, 5)
    return round(min(max(height / width, 0.5), 2.5), 4)


def design_carousel_template(template: Template, slide_count: int | None, brand: dict[str, str]) -> CarouselTemplate | None:
    """The uploaded design as a template the content model fills: a layout per page, with a
    field per content placeholder; brand placeholders come filled with the doctor's details."""
    pages = placeholder_pages(template)
    if pages is None:
        return None
    filled = tuple(
        tuple(
            {**p, "text": brand.get(p.get("source") or "clinic_name", "")} if p["role"] == "brand" else p
            for p in page if p["role"] != "fixed"
        )
        for page in pages
    )
    layouts = tuple(
        SlideLayout(
            purpose=_purpose(i, len(pages)),
            fields=tuple(Text(p["name"], p["max_chars"], p["hint"]) for p in page if p["role"] == "content"),
        )
        for i, page in enumerate(pages)
    )
    built = CarouselTemplate(
        key=f"design-{template.id}", name=template.name, description=template.description, tier=template.required_tier,
        image_style="", slides=layouts, design=filled, design_aspect=_aspect(template),
    )
    return built.sized(slide_count)


async def carousel_template_for(db: AsyncSession, project: ContentProject, slide_count: int | None = None) -> CarouselTemplate | None:
    """The template a project's carousel is written in: a designed one (carousel_templates.py)
    or an uploaded design with placeholders. None for a plain carousel."""
    count = slide_count if slide_count is not None else project.slide_count
    if project.template_layout:
        return get_template(project.template_layout, count)
    if project.template is None or placeholder_pages(project.template) is None:
        return None
    doctor = await db.get(Doctor, project.doctor_id)
    return design_carousel_template(project.template, count, brand_values(doctor))


def page_for_slide(slide: int, page_count: int) -> int:
    """Page 1 goes behind the cover; the other pages take turns behind the rest."""
    if page_count <= 1 or slide == 0:
        return 0
    return 1 + (slide - 1) % (page_count - 1)


async def attach_design(
    db: AsyncSession, project: ContentProject, design: Sequence[str], slide_count: int, pages: Sequence[int | None] = (),
) -> list[dict | None]:
    """Copies the design's pages into the project's studio library and returns, per slide,
    the background_image that lays its page behind it: the slide's own page in `pages` (a
    placeholder design's slides say which page they are), else page_for_slide. A page
    missing from storage leaves its slides without a background rather than failing."""
    storage = get_storage_provider()

    def page_of(i: int) -> int:
        page = pages[i] if i < len(pages) else None
        return page if isinstance(page, int) and 0 <= page < len(design) else page_for_slide(i, len(design))

    needed = sorted({page_of(i) for i in range(slide_count)})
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
        row = rows.get(page_of(i))
        layout.append(
            {"image_id": row.id, "overlay": DESIGN_BACKGROUND_OVERLAY, "tone": "dark", "span": 1, "part": 0} if row else None
        )
    return layout
