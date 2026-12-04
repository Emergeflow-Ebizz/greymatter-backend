"""Template designs uploaded from the admin panel: a PDF (one page per slide) or an image
becomes page images, doctors see them with the template, and a carousel made with it has
the pages behind its slides instead of AI backgrounds. Fake storage, mock providers."""

import io

import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.enums import AssetKey, ContentType, PlanTier
from app.models.project import ContentAsset, ProjectStudioImage
from app.models.template import Template
from app.services.template_designs import DesignError, design_pages, page_for_slide
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions

KEY = {"X-Internal-Key": "test-internal-key"}


def _pdf(pages: int, size=(540, 675)) -> bytes:
    images = [Image.new("RGB", size, colour) for colour in ["#D7373F", "#0D519B", "#2C8C7E", "#E0861A"] * 3][:pages]
    out = io.BytesIO()
    images[0].save(out, "PDF", save_all=True, append_images=images[1:])
    return out.getvalue()


def _png(size=(1080, 1350)) -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", size, (200, 30, 30, 128)).save(out, "PNG")
    return out.getvalue()


# ---------- Conversion ----------

def test_each_pdf_page_becomes_a_1080px_jpeg():
    pages = design_pages(_pdf(3))
    assert len(pages) == 3
    for page in pages:
        image = Image.open(io.BytesIO(page))
        assert image.format == "JPEG" and image.size == (1080, 1350)


def test_an_image_is_a_one_page_design():
    pages = design_pages(_png((2160, 2700)))
    assert len(pages) == 1 and Image.open(io.BytesIO(pages[0])).size == (1080, 1350)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "empty"),
        (b"hello, not a design", r"PDF \(one page per slide\), PNG or JPG"),
        (b"%PDF-1.7 broken", "can't be opened"),
        (_pdf(11), "at most 10 slides"),
        (_pdf(1, size=(200, 1000)), "too long and thin"),
    ],
)
def test_unusable_uploads_say_why(data, message):
    with pytest.raises(DesignError, match=message):
        design_pages(data)


def test_page_one_is_the_cover_and_the_others_take_turns():
    assert [page_for_slide(i, 1) for i in range(4)] == [0, 0, 0, 0]
    assert [page_for_slide(i, 3) for i in range(6)] == [0, 1, 2, 1, 2, 1]


# ---------- Upload, doctors' template list, generation ----------

async def _template(db: AsyncSession, **kw) -> Template:
    template = Template(
        name=kw.get("name", "Admin Upload"), category=kw.get("category", ContentType.CAROUSEL),
        required_tier=PlanTier.FREE, description="From the admin panel", layout=kw.get("layout"),
    )
    db.add(template)
    await db.commit()
    return template


@pytest.mark.asyncio
async def test_an_uploaded_design_reaches_doctors_and_their_carousels(
    client: AsyncClient, db_session: AsyncSession, fake_storage, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "internal_api_key", "test-internal-key")
    template = await _template(db_session)

    r = await client.put(
        f"/api/v1/internal/templates/{template.id}/design", headers=KEY,
        files={"file": ("design.pdf", _pdf(3), "application/pdf")},
    )
    assert r.status_code == 200, r.text
    assert len(r.json()["pages"]) == 3
    await db_session.refresh(template)
    template_keys = list(template.design_pages)
    assert all(key in fake_storage.objects for key in template_keys)

    # Doctors see the pages with the template.
    await seed_plan_definitions(db_session)
    headers = auth_headers((await register_doctor(client, email="design@example.com"))["access_token"])
    listed = next(t for t in (await client.get("/api/v1/templates", headers=headers)).json() if t["id"] == template.id)
    assert len(listed["design_pages"]) == 3 and listed["layout"] is None

    # A carousel made with it has the pages behind its slides, page 1 behind the cover.
    project = await client.post(
        "/api/v1/projects",
        json={"name": "BP", "topic": "Blood pressure basics", "content_type": "Carousel", "template_id": template.id, "slide_count": 5},
        headers=headers,
    )
    assert project.status_code in (200, 201), project.text
    project_id = project.json()["id"]
    r = await client.post(f"/api/v1/internal/projects/{project_id}/retry-generation", headers=KEY)
    assert r.status_code == 200, r.text

    carousel = await db_session.scalar(
        select(ContentAsset).where(ContentAsset.project_id == project_id, ContentAsset.key == AssetKey.CAROUSEL)
    )
    images = (await db_session.scalars(select(ProjectStudioImage).where(ProjectStudioImage.project_id == project_id))).all()
    assert sorted(i.original_filename for i in images) == ["Template design, page 1", "Template design, page 2", "Template design, page 3"]
    by_id = {i.id: i for i in images}
    pages = [by_id[s["background_image"]["image_id"]].original_filename[-1] for s in carousel.content["slides"]]
    assert pages[:4] == ["1", "2", "3", "2"]
    assert all(s["background_image"]["overlay"] == 0 for s in carousel.content["slides"])
    # The project has its own copies, so the template's files can change freely.
    assert not {i.storage_key for i in images} & set(template_keys)

    # Removing the design deletes the template's files but not the project's copies.
    r = await client.delete(f"/api/v1/internal/templates/{template.id}/design", headers=KEY)
    assert r.json()["pages"] == []
    assert not set(template_keys) & set(fake_storage.objects)
    assert all(i.storage_key in fake_storage.objects for i in images)
    listed = next(t for t in (await client.get("/api/v1/templates", headers=headers)).json() if t["id"] == template.id)
    assert listed["design_pages"] == []


@pytest.mark.asyncio
async def test_a_new_upload_replaces_the_old_pages(client: AsyncClient, db_session: AsyncSession, fake_storage, monkeypatch):
    monkeypatch.setattr(settings, "internal_api_key", "test-internal-key")
    template = await _template(db_session)
    url = f"/api/v1/internal/templates/{template.id}/design"
    await client.put(url, headers=KEY, files={"file": ("a.pdf", _pdf(2), "application/pdf")})
    await db_session.refresh(template)
    old = list(template.design_pages)

    r = await client.put(url, headers=KEY, files={"file": ("b.png", _png(), "image/png")})
    assert r.status_code == 200 and len(r.json()["pages"]) == 1
    assert not set(old) & set(fake_storage.objects)


@pytest.mark.asyncio
async def test_designs_only_go_on_plain_carousel_templates(client: AsyncClient, db_session: AsyncSession, fake_storage, monkeypatch):
    monkeypatch.setattr(settings, "internal_api_key", "test-internal-key")
    # Ids up front: each failed request rolls back the shared session, expiring its rows.
    designed = (await _template(db_session, name="Built In", layout="vitals")).id
    post = (await _template(db_session, name="A Post", category=ContentType.SINGLE_POST)).id
    plain = (await _template(db_session, name="Plain")).id
    pdf = {"file": ("d.pdf", _pdf(1), "application/pdf")}

    assert (await client.put(f"/api/v1/internal/templates/{designed}/design", headers=KEY, files=pdf)).status_code == 409
    assert (await client.put(f"/api/v1/internal/templates/{post}/design", headers=KEY, files=pdf)).status_code == 400
    r = await client.put(f"/api/v1/internal/templates/{plain}/design", headers=KEY, files={"file": ("x.txt", b"text", "text/plain")})
    assert r.status_code == 400 and "PDF" in r.json()["detail"]
    assert (await client.put("/api/v1/internal/templates/999999/design", headers=KEY, files=pdf)).status_code == 404
    # Without the shared key, nothing.
    assert (await client.put(f"/api/v1/internal/templates/{plain}/design", files=pdf)).status_code == 401
