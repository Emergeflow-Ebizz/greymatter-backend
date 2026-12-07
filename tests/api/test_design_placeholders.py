"""Placeholders in an uploaded PDF design: its sample text is found, taken out of the slide
backgrounds and replaced with the doctor's words. Fake storage, mock providers."""

import ctypes
import io

import pypdfium2 as pdfium
import pypdfium2.raw as raw
import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.enums import AssetKey, ContentType, PlanTier
from app.models.project import ContentAsset, ProjectStudioImage
from app.models.template import Template
from app.services import design_placeholders
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions
from tests.api.test_studio_endpoints import _web_token

KEY = {"X-Internal-Key": "test-internal-key"}
W, H = 540, 675
BACKGROUND = (20, 60, 150)


def _text(doc, page, text: str, x: float, y: float, size: float, colour=(255, 255, 255), angle: float = 0):
    """`text` with its baseline starting at (x, y) from the bottom left, in Helvetica."""
    import math

    obj = raw.FPDFPageObj_NewTextObj(doc.raw, b"Helvetica", ctypes.c_float(size))
    wide = ctypes.create_string_buffer((text + "\0").encode("utf-16-le"))
    raw.FPDFText_SetText(obj, ctypes.cast(wide, raw.FPDF_WIDESTRING))
    raw.FPDFPageObj_SetFillColor(obj, *colour, 255)
    a = math.radians(angle)
    raw.FPDFPageObj_Transform(obj, math.cos(a), math.sin(a), -math.sin(a), math.cos(a), x, y)
    raw.FPDFPage_InsertObject(page.raw, obj)


def _rect(page, x, y, w, h, colour):
    obj = raw.FPDFPageObj_CreateNewRect(x, y, w, h)
    raw.FPDFPageObj_SetFillColor(obj, *colour, 255)
    raw.FPDFPath_SetDrawMode(obj, raw.FPDF_FILLMODE_WINDING, False)
    raw.FPDFPage_InsertObject(page.raw, obj)


def _design_pdf(pages: int = 3) -> bytes:
    """A carousel design as Canva exports it: a coloured page, a series label on every page,
    a big title with a short underline under one word, a paragraph, and a handle."""
    doc = pdfium.PdfDocument.new()
    for n in range(pages):
        page = doc.new_page(W, H)
        _rect(page, 0, 0, W, H, BACKGROUND)
        _text(doc, page, "FOCUS NOTES", 380, 620, 14)
        _text(doc, page, f"Sample Title {n + 1}", 40, 480, 44)
        _text(doc, page, "Two words", 40, 430, 44)
        _rect(page, 40, 420, 120, 4, (250, 200, 0))  # the underline under "Two"
        _text(doc, page, "A first line of the sample body text here", 40, 300, 16)
        _text(doc, page, "and a second line that carries on below it", 40, 280, 16)
        _text(doc, page, "and a third line to make it a paragraph.", 40, 260, 16)
        if n == pages - 1:
            _text(doc, page, "@reallygreatsite", 40, 60, 14)
        raw.FPDFPage_GenerateContent(page.raw)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _pixel(jpeg: bytes, x: float, y: float) -> tuple[int, int, int]:
    """The colour at (x, y) points from the bottom left of the page."""
    image = Image.open(io.BytesIO(jpeg)).convert("RGB")
    scale = image.width / W
    return image.getpixel((round(x * scale), round((H - y) * scale)))


def _close(a, b, tolerance=40) -> bool:
    return all(abs(p - q) <= tolerance for p, q in zip(a, b))


# ---------- Detection ----------

def test_sample_text_becomes_placeholders_with_roles():
    pages, size = design_placeholders.detect(_design_pdf())
    assert size == (W, H) and len(pages) == 3
    first = {p["sample"]: p for p in pages[0]}
    assert set(first) == {"FOCUS NOTES", "Sample Title 1\nTwo words", "A first line of the sample body text here\nand a second line that carries on below it\nand a third line to make it a paragraph."}
    # The label on every page stays as designed; the largest text is the title; the paragraph the body.
    assert first["FOCUS NOTES"]["role"] == "fixed"
    title = first["Sample Title 1\nTwo words"]
    assert (title["role"], title["name"], title["lines"], title["align"]) == ("content", "title", 2, "left")
    assert title["color"] == "#FFFFFF" and title["font"] == "Inter" and title["decorations"]
    assert abs(title["size"] - 44 / W) < 0.002 and abs(title["x"] - 40 / W) < 0.03
    body = next(p for p in pages[0] if p["name"] == "body")
    assert body["lines"] == 3 and body["max_chars"] > 100 and "sample" in body["hint"]
    # A handle is brand: the doctor's details go there.
    handle = next(p for p in pages[2] if p["sample"] == "@reallygreatsite")
    assert (handle["role"], handle["source"]) == ("brand", "clinic_name")


def test_rotated_text_keeps_its_angle():
    doc = pdfium.PdfDocument.new()
    page = doc.new_page(W, H)
    _text(doc, page, "Turned headline", 60, 300, 40, angle=18)
    raw.FPDFPage_GenerateContent(page.raw)
    out = io.BytesIO()
    doc.save(out)
    [[p]], _ = design_placeholders.detect(out.getvalue())
    assert p["angle"] == -18 and p["sample"] == "Turned headline"


def test_backgrounds_lose_the_content_text_and_its_marks_but_keep_the_rest():
    data = _design_pdf()
    pages, _ = design_placeholders.detect(data)
    previews = design_placeholders.render(data)
    backgrounds = design_placeholders.render(data, pages)
    # Inside the "S" of the title (white in the design), and the yellow underline.
    title_dot, underline = (44, 490), (100, 422)
    assert _close(_pixel(previews[0], *underline), (250, 200, 0))
    assert _close(_pixel(backgrounds[0], *underline), BACKGROUND)
    assert any(not _close(_pixel(previews[0], 40 + dx, 485), BACKGROUND) for dx in range(0, 30, 2))
    assert all(_close(_pixel(backgrounds[0], 40 + dx, 485), BACKGROUND) for dx in range(0, 30, 2)), title_dot
    # The fixed label stays in the background.
    assert any(not _close(_pixel(backgrounds[0], 380 + dx, 624), BACKGROUND) for dx in range(0, 60, 2))


# ---------- Admin upload and review ----------

async def _template(db: AsyncSession) -> Template:
    template = Template(name="Focus Notes", category=ContentType.CAROUSEL, required_tier=PlanTier.FREE, description="Canva")
    db.add(template)
    await db.commit()
    return template


@pytest.mark.asyncio
async def test_admin_uploads_a_pdf_and_corrects_its_placeholders(client: AsyncClient, db_session: AsyncSession, fake_storage, monkeypatch):
    monkeypatch.setattr(settings, "internal_api_key", "test-internal-key")
    template = await _template(db_session)
    url = f"/api/v1/internal/templates/{template.id}/design"

    r = await client.put(url, headers=KEY, files={"file": ("focus.pdf", _design_pdf(), "application/pdf")})
    assert r.status_code == 200, r.text
    out = r.json()
    assert len(out["pages"]) == len(out["backgrounds"]) == len(out["placeholders"]) == 3
    assert out["size"] == [W, H]
    assert all("runs" not in p for page in out["placeholders"] for p in page)
    await db_session.refresh(template)
    spec = template.design_spec
    assert spec["source"] in fake_storage.objects and all(k in fake_storage.objects for k in spec["previews"])
    old_backgrounds = list(template.design_pages)

    # The admin keeps the title of page 1 as designed and renames the body.
    title = next(p for p in out["placeholders"][0] if p["name"] == "title")
    body = next(p for p in out["placeholders"][0] if p["name"] == "body")
    r = await client.patch(
        f"{url}/placeholders", headers=KEY,
        json={"placeholders": [{"id": title["id"], "role": "fixed"}, {"id": body["id"], "name": "paragraph", "max_chars": 150, "font": "Poppins"}]},
    )
    assert r.status_code == 200, r.text
    edited = {p["id"]: p for p in r.json()["placeholders"][0]}
    assert edited[title["id"]]["role"] == "fixed"
    assert (edited[body["id"]]["name"], edited[body["id"]]["max_chars"], edited[body["id"]]["font"]) == ("paragraph", 150, "Poppins")
    # New backgrounds: the fixed title is back in page 1's; the old files are gone.
    await db_session.refresh(template)
    assert not set(old_backgrounds) & set(fake_storage.objects)
    page_one = fake_storage.objects[template.design_pages[0]]
    assert any(not _close(_pixel(page_one, 40 + dx, 485), BACKGROUND) for dx in range(0, 30, 2))
    # Before the failing calls below: each rolls back the shared session, expiring its rows.
    keys = [*template.design_pages, *template.design_spec["previews"], template.design_spec["source"]]

    for bad, message in [
        ({"id": "p9-9", "role": "fixed"}, "no placeholder"),
        ({"id": body["id"], "role": "picture"}, "role must be"),
        ({"id": body["id"], "font": "Comic Sans"}, "studio's fonts"),
        ({"id": body["id"], "color": "red"}, "#RRGGBB"),
        ({"id": body["id"], "runs": [[0]]}, "can't be changed"),
    ]:
        r = await client.patch(f"{url}/placeholders", headers=KEY, json={"placeholders": [bad]})
        assert r.status_code == 400 and message in r.json()["detail"], (bad, r.text)

    # Removing the design removes every file it kept.
    r = await client.delete(url, headers=KEY)
    assert r.status_code == 200 and r.json()["placeholders"] is None
    assert not set(keys) & set(fake_storage.objects)


@pytest.mark.asyncio
async def test_an_image_upload_has_no_placeholders(client: AsyncClient, db_session: AsyncSession, fake_storage, monkeypatch):
    monkeypatch.setattr(settings, "internal_api_key", "test-internal-key")
    template = await _template(db_session)
    png = io.BytesIO()
    Image.new("RGB", (1080, 1350), "#123456").save(png, "PNG")
    r = await client.put(
        f"/api/v1/internal/templates/{template.id}/design", headers=KEY, files={"file": ("d.png", png.getvalue(), "image/png")}
    )
    assert r.status_code == 200 and r.json()["placeholders"] is None and r.json()["backgrounds"] == []
    r = await client.patch(
        f"/api/v1/internal/templates/{template.id}/design/placeholders", headers=KEY, json={"placeholders": [{"id": "p1-1"}]}
    )
    assert r.status_code == 400 and "no placeholders" in r.json()["detail"]


# ---------- The doctor's carousel ----------

@pytest.mark.asyncio
async def test_a_carousel_made_with_the_design_fills_its_placeholders(
    client: AsyncClient, db_session: AsyncSession, fake_storage, monkeypatch
):
    monkeypatch.setattr(settings, "internal_api_key", "test-internal-key")
    template = await _template(db_session)
    r = await client.put(
        f"/api/v1/internal/templates/{template.id}/design", headers=KEY,
        files={"file": ("focus.pdf", _design_pdf(4), "application/pdf")},
    )
    assert r.status_code == 200, r.text
    await db_session.refresh(template)
    previews = template.design_spec["previews"]

    await seed_plan_definitions(db_session)
    await register_doctor(client, email="placeholders@example.com", clinic_name="Sunrise Heart Clinic")
    token = await _web_token(client, "placeholders@example.com")
    headers = auth_headers(token)
    # Doctors pick from the pages as designed, with their sample words.
    listed = next(t for t in (await client.get("/api/v1/templates", headers=headers)).json() if t["id"] == template.id)
    assert len(listed["design_pages"]) == 4 and all(k.split("/")[-1] in u for k, u in zip(previews, listed["design_pages"]))

    project = await client.post(
        "/api/v1/projects",
        json={"name": "Sleep", "topic": "Sleep and heart health", "content_type": "Carousel", "template_id": template.id},
        headers=headers,
    )
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]
    r = await client.post(f"/api/v1/internal/projects/{project_id}/retry-generation", headers=KEY)
    assert r.status_code == 200, r.text

    carousel = await db_session.scalar(
        select(ContentAsset).where(ContentAsset.project_id == project_id, ContentAsset.key == AssetKey.CAROUSEL)
    )
    slides = carousel.content["slides"]
    # A slide per page: the cover first, the closing page last.
    assert [s["design"]["page"] for s in slides] == [0, 1, 2, 3]
    assert all(s["design"]["aspect"] == 1.25 for s in slides)
    for slide in slides:
        boxes = slide["design"]["boxes"]
        roles = {b["name"]: b for b in boxes}
        assert "FOCUS NOTES" not in [b["text"] for b in boxes]  # fixed: it's in the background
        assert "Sleep and heart health" in roles["title"]["text"] and slide["heading"] == roles["title"]["text"]
        assert "body" in roles and slide["body"] == roles["body"]["text"]
        assert all(k not in b for b in boxes for k in ("runs", "sample", "hint"))
    brand = next(b for b in slides[3]["design"]["boxes"] if b["role"] == "brand")
    assert brand["text"] == "Sunrise Heart Clinic"
    # Each slide has its own page's clean background, copied into the project.
    images = {i.id: i for i in (await db_session.scalars(select(ProjectStudioImage).where(ProjectStudioImage.project_id == project_id))).all()}
    assert [images[s["background_image"]["image_id"]].original_filename for s in slides] == [
        f"Template design, page {n}" for n in (1, 2, 3, 4)
    ]

    # The studio shows and saves the boxes; the doctor's edit sticks and mirrors to the heading.
    ws = await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)
    assert ws.status_code == 200, ws.text
    content = ws.json()["content"]["English"] if "English" in ws.json()["content"] else next(iter(ws.json()["content"].values()))
    edited = content["slides"]
    title = next(b for b in edited[0]["design"]["boxes"] if b["name"] == "title")
    title["text"] = "Sleep Is Heart Medicine"
    r = await client.put(
        f"/api/v1/studio/projects/{project_id}", headers=headers,
        json={"language": "English", "design": ws.json()["design"], "slides": edited, "caption": content["caption"], "hashtags": []},
    )
    assert r.status_code == 200, r.text
    await db_session.refresh(carousel)
    assert carousel.content["slides"][0]["heading"] == "Sleep Is Heart Medicine"
