import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.doctor import Doctor
from app.models.enums import ContentType, PlanTier
from app.models.template import Template
from app.models.usage import UsageQuota
from app.api.v1.endpoints.studio import MAX_STUDIO_IMAGE_BYTES
from app.schemas.studio import MAX_STUDIO_IMAGES, STUDIO_FONTS, StudioDesign
from tests.api.helpers import (
    PNG_BYTES,
    FakeStorageProvider,
    auth_headers,
    register_doctor,
    seed_plan_definitions,
    seed_template,
)

_CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36"
_PASSWORD = "Testpass123!"


async def _web(client: AsyncClient, email: str) -> dict:
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": _PASSWORD, "device_label": "Web browser"},
        headers={"User-Agent": _CHROME},
    )
    return auth_headers(response.json()["access_token"])


async def _studio(client: AsyncClient, db_session: AsyncSession, email: str, approve: bool = True) -> tuple[dict, int, dict]:
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email=email)
    headers = await _web(client, email)
    project = await client.post(
        "/api/v1/projects", json={"name": "BP", "topic": "Blood pressure basics", "content_type": "Carousel"}, headers=headers
    )
    project_id = project.json()["id"]
    if approve:
        assert (await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)).status_code == 200
    return headers, project_id, body


async def _set_tier(db_session: AsyncSession, doctor_id: int, tier: PlanTier) -> None:
    await db_session.execute(update(Doctor).where(Doctor.id == doctor_id).values(plan_tier=tier))
    await db_session.commit()


def _save_body(workspace: dict, language: str = "English", **overrides) -> dict:
    content = workspace["content"][language]
    body = {
        "language": language,
        "slides": content["slides"],
        "caption": content["caption"],
        "hashtags": content["hashtags"],
        "design": workspace["design"],
        "template_id": workspace["project"].get("template_id"),
    }
    body.update(overrides)
    return body


@pytest.mark.asyncio
async def test_workspace_has_editor_defaults(client: AsyncClient, db_session: AsyncSession):
    await seed_template(db_session)  # FREE carousel template
    headers, project_id, _ = await _studio(client, db_session, "ws@example.com")

    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()

    # Logo follows Brand preferences' watermark corner ("br" by default); photo takes the other bottom corner.
    # The typeface is a random pick, held steady for the project until a design is saved.
    font = ws["design"].pop("font_family")
    assert font in STUDIO_FONTS
    assert ws["design"] == {
        "background": {"kind": "template"}, "text_color": "auto", "font_size": 27,
        "photo_position": "bl", "logo_position": "br", "doctor_name": True, "closing_slide": True, "closing_cta": None,
    }
    again = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    assert again["design"]["font_family"] == font
    assert len(ws["content"]["English"]["slides"]) == 4
    assert ws["content"]["English"]["caption"]
    variants = {v["language"]: v for v in ws["variants"]}
    assert variants["English"] == {"language": "English", "is_base": True, "exists": True, "locked": False}
    assert variants["Hindi"]["locked"] is True and variants["Hindi"]["exists"] is False  # FREE plan
    assert [t["name"] for t in ws["templates"]] == ["Clinical Carousel"] and ws["templates"][0]["unlocked"] is True


def test_new_projects_get_a_spread_of_random_typefaces():
    from types import SimpleNamespace

    from app.services.studio_design import default_design as _default_design

    prefs = SimpleNamespace(brand_preferences={})
    picks = {_default_design(SimpleNamespace(id=i), prefs).font_family for i in range(1, 201)}
    assert len(picks) > 40 and picks <= set(STUDIO_FONTS)


def test_design_accepts_every_studio_font_and_rejects_unknown_ones():
    for font in STUDIO_FONTS:
        assert StudioDesign(font_family=font).font_family == font
    with pytest.raises(ValueError):
        StudioDesign(font_family="Comic Sans MS")


@pytest.mark.asyncio
async def test_save_persists_slides_caption_and_design_together(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, _ = await _studio(client, db_session, "save@example.com")
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    slides = ws["content"]["English"]["slides"]
    original_image = slides[0].get("image_url")

    edited = [{**slides[0], "heading": "Feeling fine is not proof of normal pressure", "layout": {"x": 10, "y": 55}}]
    edited += slides[2:]  # slide 2 deleted
    edited.append({"heading": "Bring the log to your next visit", "body": ""})  # slide added
    design = {
        "background": {"kind": "gradient", "from_color": "#0D519B", "to_color": "#78B833", "angle": 160},
        "text_color": "#FFFFFF", "font_family": "Manrope", "font_size": 32,
        "photo_position": "br", "logo_position": "tr", "doctor_name": False, "closing_slide": False, "closing_cta": "Call the clinic today",
    }
    response = await client.put(
        f"/api/v1/studio/projects/{project_id}",
        json=_save_body(ws, slides=edited, caption="Know your numbers.", hashtags=["#BP"], design=design),
        headers=headers,
    )
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["design"] == design
    assert [s["heading"] for s in saved["content"]["English"]["slides"]] == [s["heading"] for s in edited]
    assert saved["content"]["English"]["slides"][0]["layout"] == {"x": 10.0, "y": 55.0, "w": None, "scale": 1.0}
    assert saved["content"]["English"]["slides"][0].get("image_url") == original_image

    # The project's own assets carry it, so every other screen (and mobile) sees the edit.
    project = (await client.get(f"/api/v1/projects/{project_id}", headers=headers)).json()
    carousel = next(a for a in project["assets"] if a["key"] == "carousel")["content"]
    caption = next(a for a in project["assets"] if a["key"] == "caption")["content"]
    assert len(carousel["slides"]) == 4 and carousel["slides"][-1]["heading"] == "Bring the log to your next visit"
    assert caption == {"caption": "Know your numbers.", "hashtags": ["#BP"]}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"design": {"photo_position": "tr", "logo_position": "tr"}},
        {"design": {"background": {"kind": "solid", "color": "blue"}}},
        {"design": {"font_size": 99}},
        {"slides": []},
        {"slides": [{"heading": "x"}] * 11},
        {"slides": [{"heading": "x" * 161}]},
    ],
)
async def test_save_rejects_invalid_input(client: AsyncClient, db_session: AsyncSession, change: dict):
    headers, project_id, _ = await _studio(client, db_session, f"invalid{abs(hash(str(change))) % 10**6}@example.com")
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    body = _save_body(ws)
    if "design" in change:
        body["design"] = {**ws["design"], **change["design"]}
    else:
        body.update(change)
    assert (await client.put(f"/api/v1/studio/projects/{project_id}", json=body, headers=headers)).status_code == 422


@pytest.mark.asyncio
async def test_saving_approved_content_reopens_review(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, _ = await _studio(client, db_session, "reopen@example.com")
    await client.post(f"/api/v1/projects/{project_id}/review", json={"reviewed": True}, headers=headers)
    assert (await client.post(f"/api/v1/projects/{project_id}/approve", headers=headers)).json()["status"] == "Approved"
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()

    saved = (await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws), headers=headers)).json()
    assert saved["project"]["status"] == "In Review" and saved["project"]["reviewed"] is False


@pytest.mark.asyncio
async def test_save_before_assets_exist_is_a_clear_409(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, _ = await _studio(client, db_session, "noassets@example.com", approve=False)
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    assert ws["content"] == {}
    body = {"language": "English", "slides": [{"heading": "x"}], "caption": "", "hashtags": [], "design": ws["design"]}
    response = await client.put(f"/api/v1/studio/projects/{project_id}", json=body, headers=headers)
    assert response.status_code == 409 and "strategy" in response.json()["detail"]


@pytest.mark.asyncio
async def test_template_change_respects_plan_and_category(client: AsyncClient, db_session: AsyncSession):
    free = await seed_template(db_session, PlanTier.FREE)
    pro = await seed_template(db_session, PlanTier.PRO)
    post_template = Template(name="Post card", category=ContentType.SINGLE_POST, required_tier=PlanTier.FREE, description="-")
    db_session.add(post_template)
    await db_session.commit()
    # Ids read now: a refused request rolls the shared test session back, expiring these objects.
    free_id, pro_id, post_id = free.id, pro.id, post_template.id
    headers, project_id, _ = await _studio(client, db_session, "template@example.com")
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()

    ok = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, template_id=free_id), headers=headers)
    assert ok.status_code == 200 and ok.json()["project"]["template_id"] == free_id
    locked = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, template_id=pro_id), headers=headers)
    assert locked.status_code == 403 and locked.json()["required_tier"] == "PRO"
    wrong = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, template_id=post_id), headers=headers)
    assert wrong.status_code == 404


@pytest.mark.asyncio
async def test_language_variants_need_pro(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, _ = await _studio(client, db_session, "variantfree@example.com")
    response = await client.post(f"/api/v1/studio/projects/{project_id}/variants", json={"language": "Hindi"}, headers=headers)
    assert response.status_code == 403 and response.json()["required_tier"] == "PRO"


@pytest.mark.asyncio
async def test_hindi_variant_is_written_in_hindi_and_edited_independently(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _studio(client, db_session, "variant@example.com")
    doctor_id = body["doctor"]["id"]
    await _set_tier(db_session, doctor_id, PlanTier.PRO)
    used_before = (await db_session.execute(select(UsageQuota.credits_used).where(UsageQuota.doctor_id == doctor_id))).scalar_one()

    created = await client.post(f"/api/v1/studio/projects/{project_id}/variants", json={"language": "Hindi"}, headers=headers)
    assert created.status_code == 200, created.text
    ws = created.json()
    english, hindi = ws["content"]["English"], ws["content"]["Hindi"]
    assert len(hindi["slides"]) == len(english["slides"])
    assert all(h["heading"].startswith("[Hindi] ") for h in hindi["slides"])  # written in Hindi (the mock tags it)
    assert [h.get("image_url") for h in hindi["slides"]] == [e.get("image_url") for e in english["slides"]]
    assert next(v for v in ws["variants"] if v["language"] == "Hindi")["exists"] is True
    await db_session.commit()
    used_after = (await db_session.execute(select(UsageQuota.credits_used).where(UsageQuota.doctor_id == doctor_id))).scalar_one()
    assert used_after == used_before + 4

    saved = await client.put(
        f"/api/v1/studio/projects/{project_id}",
        json=_save_body(ws, language="Hindi", caption="हिन्दी कैप्शन"),
        headers=headers,
    )
    assert saved.json()["content"]["Hindi"]["caption"] == "हिन्दी कैप्शन"
    assert saved.json()["content"]["English"]["caption"] == english["caption"]  # original untouched


@pytest.mark.asyncio
async def test_saving_a_language_that_was_never_created_is_404(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _studio(client, db_session, "novariant@example.com")
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    request = {**_save_body(ws), "language": "Marathi"}
    response = await client.put(f"/api/v1/studio/projects/{project_id}", json=request, headers=headers)
    assert response.status_code == 404 and "Marathi" in response.json()["detail"]


@pytest.mark.asyncio
async def test_caption_regenerates_per_language_with_the_footer(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _studio(client, db_session, "caption@example.com")
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    await client.patch("/api/v1/settings", json={"disclaimer_text": "Educational only."}, headers=headers)
    await client.post(f"/api/v1/studio/projects/{project_id}/variants", json={"language": "Marathi"}, headers=headers)

    base = await client.post(f"/api/v1/studio/projects/{project_id}/caption/regenerate", json={"language": "English"}, headers=headers)
    assert base.status_code == 200
    assert base.json()["content"]["English"]["caption"].endswith("\n\nEducational only.")
    marathi = await client.post(f"/api/v1/studio/projects/{project_id}/caption/regenerate", json={"language": "Marathi"}, headers=headers)
    assert "(Marathi)" in marathi.json()["content"]["Marathi"]["caption"]  # mock caption names its language


@pytest.mark.asyncio
async def test_editor_routes_are_web_only(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, _ = await _studio(client, db_session, "mobileeditor@example.com")
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    mobile_login = await client.post(
        "/api/v1/auth/login", json={"email": "mobileeditor@example.com", "password": _PASSWORD},
        headers={"User-Agent": "okhttp/4.12.0"},
    )
    mobile = auth_headers(mobile_login.json()["access_token"])
    calls = [
        client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws), headers=mobile),
        client.post(f"/api/v1/studio/projects/{project_id}/variants", json={"language": "Hindi"}, headers=mobile),
        client.post(f"/api/v1/studio/projects/{project_id}/caption/regenerate", json={"language": "English"}, headers=mobile),
    ]
    for call in calls:
        response = await call
        assert response.status_code == 403 and response.json()["code"] == "web_only"


def _upload_background(client: AsyncClient, project_id: int, headers: dict, data: bytes = PNG_BYTES, content_type: str = "image/png"):
    return client.post(
        f"/api/v1/studio/projects/{project_id}/background-images",
        files={"file": ("clinic.png", data, content_type)},
        headers=headers,
    )


@pytest.mark.asyncio
async def test_background_image_upload_and_use_on_a_slide(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider
):
    headers, project_id, _ = await _studio(client, db_session, "bg@example.com")

    stored_before = len(fake_storage.objects)  # the carousel's own AI backgrounds
    response = await _upload_background(client, project_id, headers)
    assert response.status_code == 201, response.text
    images = [i for i in response.json()["background_images"] if not i["generated"]]
    assert len(images) == 1 and images[0]["original_filename"] == "clinic.png"
    assert images[0]["url"].startswith("https://fake.test/presigned/studio-backgrounds/")
    assert "storage_key" not in images[0]
    assert len(fake_storage.objects) == stored_before + 1

    ws = response.json()
    slides = ws["content"]["English"]["slides"]
    slides[1]["background_image"] = {"image_id": images[0]["id"], "overlay": 55, "tone": "light"}
    saved = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=slides), headers=headers)
    assert saved.status_code == 200, saved.text
    assert saved.json()["content"]["English"]["slides"][1]["background_image"] == {
        "image_id": images[0]["id"], "overlay": 55, "tone": "light", "span": 1, "part": 0
    }
    # The other slides keep the AI panorama the carousel was generated with.
    assert saved.json()["content"]["English"]["slides"][0]["background_image"]["span"] == 4


@pytest.mark.asyncio
async def test_background_image_validation(client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider):
    headers, project_id, _ = await _studio(client, db_session, "bgval@example.com")

    wrong_type = await _upload_background(client, project_id, headers, b"GIF89a", "image/gif")
    assert wrong_type.status_code == 400
    too_big = await _upload_background(client, project_id, headers, b"0" * (MAX_STUDIO_IMAGE_BYTES + 1))
    assert too_big.status_code == 400 and "5MB" in too_big.json()["detail"]

    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    slides = ws["content"]["English"]["slides"]
    slides[0]["background_image"] = {"image_id": 999999}
    unknown = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=slides), headers=headers)
    assert unknown.status_code == 404 and "Slide 1" in unknown.json()["detail"]

    slides[0]["background_image"] = {"image_id": 1, "overlay": 95}
    too_dark = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=slides), headers=headers)
    assert too_dark.status_code == 422

    # Mobile can't reach the library: the studio is web-only.
    mobile_login = await client.post(
        "/api/v1/auth/login", json={"email": "bgval@example.com", "password": _PASSWORD}, headers={"User-Agent": "okhttp/4.12.0"}
    )
    mobile = auth_headers(mobile_login.json()["access_token"])
    for response in (
        await _upload_background(client, project_id, mobile),
        await client.delete(f"/api/v1/studio/projects/{project_id}/background-images/1", headers=mobile),
    ):
        assert response.status_code == 403 and response.json()["code"] == "web_only"


@pytest.mark.asyncio
async def test_background_image_needs_generated_carousel_and_has_a_limit(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider
):
    headers, project_id, _ = await _studio(client, db_session, "bglimit@example.com", approve=False)
    assert (await _upload_background(client, project_id, headers)).status_code == 409

    assert (await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)).status_code == 200
    for _ in range(MAX_STUDIO_IMAGES):
        assert (await _upload_background(client, project_id, headers)).status_code == 201
    over = await _upload_background(client, project_id, headers)
    assert over.status_code == 400 and str(MAX_STUDIO_IMAGES) in over.json()["detail"]


@pytest.mark.asyncio
async def test_background_image_in_use_cannot_be_deleted(
    client: AsyncClient, db_session: AsyncSession, fake_storage: FakeStorageProvider
):
    headers, project_id, body = await _studio(client, db_session, "bgdel@example.com")
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    ws = (await _upload_background(client, project_id, headers)).json()
    image_id = next(i["id"] for i in ws["background_images"] if not i["generated"])
    slides = ws["content"]["English"]["slides"]
    slides[2]["background_image"] = {"image_id": image_id}
    await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=slides), headers=headers)

    # A language version keeps the background, so the Hindi slide uses it too.
    hindi = await client.post(f"/api/v1/studio/projects/{project_id}/variants", json={"language": "Hindi"}, headers=headers)
    assert hindi.json()["content"]["Hindi"]["slides"][2]["background_image"]["image_id"] == image_id

    blocked = await client.delete(f"/api/v1/studio/projects/{project_id}/background-images/{image_id}", headers=headers)
    assert blocked.status_code == 409
    assert "English slide 3" in blocked.json()["detail"] and "Hindi slide 3" in blocked.json()["detail"]

    for language in ("English", "Hindi"):
        ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
        slides = ws["content"][language]["slides"]
        slides[2].pop("background_image")
        saved = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, language, slides=slides), headers=headers)
        assert saved.status_code == 200, saved.text

    deleted = await client.delete(f"/api/v1/studio/projects/{project_id}/background-images/{image_id}", headers=headers)
    assert deleted.status_code == 200
    assert [i for i in deleted.json()["background_images"] if not i["generated"]] == []
    assert len(fake_storage.deleted) == 1
    missing = await client.delete(f"/api/v1/studio/projects/{project_id}/background-images/{image_id}", headers=headers)
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_text_box_size_and_style_are_saved_per_slide(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _studio(client, db_session, "boxstyle@example.com")
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    slides = ws["content"]["English"]["slides"]
    slides[0]["layout"] = {"x": 10, "y": 30, "w": 60, "scale": 1.4}
    slides[0]["text_style"] = {"bold": True, "italic": False, "underline": True}

    saved = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=slides), headers=headers)
    assert saved.status_code == 200, saved.text
    first = saved.json()["content"]["English"]["slides"][0]
    assert first["layout"] == {"x": 10, "y": 30, "w": 60, "scale": 1.4}
    assert first["text_style"] == {"bold": True, "italic": False, "underline": True}
    # An old position-only layout still loads, at normal size and the template's width.
    second = saved.json()["content"]["English"]["slides"][1]
    assert second["text_style"] is None

    hindi = await client.post(f"/api/v1/studio/projects/{project_id}/variants", json={"language": "Hindi"}, headers=headers)
    assert hindi.json()["content"]["Hindi"]["slides"][0]["text_style"]["underline"] is True
    assert hindi.json()["content"]["Hindi"]["slides"][0]["layout"]["w"] == 60

    for bad in ({"x": 10, "y": 30, "w": 5}, {"x": 10, "y": 30, "scale": 3}):
        slides[0]["layout"] = bad
        response = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=slides), headers=headers)
        assert response.status_code == 422, bad

    slides[0]["layout"] = {"x": 5, "y": 5}
    legacy = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=slides), headers=headers)
    assert legacy.json()["content"]["English"]["slides"][0]["layout"] == {"x": 5, "y": 5, "w": None, "scale": 1}


_ELEMENTS = {
    "badge": {"dx": 12.5, "dy": -4, "scale": 1.4, "hidden": False, "color": "#0E9F9A", "text": "New", "font": "Poppins", "size": 22},
    "dots_2": {"dx": 0, "dy": 0, "scale": 1, "hidden": True, "color": None, "text": None, "font": None, "size": None},
}


@pytest.mark.asyncio
async def test_moved_elements_and_the_closing_slide_round_trip(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _studio(client, db_session, "elements@example.com")
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    slides = ws["content"]["English"]["slides"]
    assert slides[0]["elements"] == {} and ws["design"]["closing_slide"] is True and ws["design"]["closing_cta"] is None

    slides[0]["elements"] = _ELEMENTS
    design = {**ws["design"], "closing_cta": "Call us to book a visit"}
    saved = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=slides, design=design),
                             headers=headers)
    assert saved.status_code == 200, saved.text
    again = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    assert again["content"]["English"]["slides"][0]["elements"] == _ELEMENTS
    assert again["design"]["closing_cta"] == "Call us to book a visit"
    # The closing slide is drawn by the clients, never stored as a slide.
    assert len(again["content"]["English"]["slides"]) == len(slides)

    # A language version keeps each slide's moved elements.
    hindi = await client.post(f"/api/v1/studio/projects/{project_id}/variants", json={"language": "Hindi"}, headers=headers)
    assert hindi.status_code == 200, hindi.text
    assert hindi.json()["content"]["Hindi"]["slides"][0]["elements"] == _ELEMENTS


@pytest.mark.asyncio
@pytest.mark.parametrize("elements", [
    {"Badge": {}},  # keys are lower-case
    {"x" * 41: {}},
    {f"e{i}": {} for i in range(61)},
    {"badge": {"dx": 101}},
    {"badge": {"scale": 0.2}},
    {"badge": {"color": "teal"}},
    {"badge": {"text": "x" * 301}},
])
async def test_bad_elements_are_refused(client: AsyncClient, db_session: AsyncSession, elements: dict):
    headers, project_id, _ = await _studio(client, db_session, "badelements@example.com")
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    slides = ws["content"]["English"]["slides"]
    slides[0]["elements"] = elements
    response = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=slides), headers=headers)
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_a_closing_call_to_action_has_a_length_limit(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, _ = await _studio(client, db_session, "closingcta@example.com")
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    design = {**ws["design"], "closing_cta": "x" * 121}
    response = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, design=design), headers=headers)
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_a_language_version_is_written_in_that_language_not_translated(client: AsyncClient, db_session: AsyncSession):
    from unittest.mock import patch

    from app.services.providers.content_generation.mock_provider import MockContentGenerationProvider

    class _Recorder(MockContentGenerationProvider):
        calls: list[dict] = []

        async def generate_content_package(self, topic, content_type, audience, tone, language, *args, **kwargs):
            self.calls.append({"language": language, **kwargs})
            return await super().generate_content_package(topic, content_type, audience, tone, language, *args, **kwargs)

    headers, project_id, body = await _studio(client, db_session, "native@example.com")
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    english = ws["content"]["English"]["slides"]
    recorder = _Recorder()
    with patch("app.api.v1.endpoints.studio.get_content_generation_provider", return_value=recorder):
        created = await client.post(f"/api/v1/studio/projects/{project_id}/variants", json={"language": "Marathi"},
                                    headers=headers)
    assert created.status_code == 200, created.text

    # One content-model call, asked for Marathi from the start, with the same number of slides
    # and the English carousel as the story to tell.
    [call] = recorder.calls
    assert call["language"] == "Marathi" and call["slide_count"] == len(english) and call["pictures"] is False
    assert {k.value for k in call["parts"]} == {"carousel", "caption"}
    assert "Write the Marathi version natively in Marathi" in call["background"]
    assert english[0]["heading"] in call["background"]
    marathi = created.json()["content"]["Marathi"]
    assert len(marathi["slides"]) == len(english)
    assert all(s["heading"].startswith("[Marathi] ") for s in marathi["slides"])
    assert [s.get("background_image") for s in marathi["slides"]] == [s.get("background_image") for s in english]
    assert "(Marathi)" in marathi["caption"]  # the mock writes the caption in the language it is asked for
    # The old stock "Educational only" disclaimer isn't added, in any language.
    assert "शैक्षणिक" not in marathi["caption"]
    assert "Educational only" not in ws["content"]["English"]["caption"]


@pytest.mark.asyncio
async def test_workspace_offers_location_keywords_and_puts_them_in_the_caption(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _studio(client, db_session, "keywords@example.com")
    await db_session.execute(
        update(Doctor).where(Doctor.id == body["doctor"]["id"]).values(specialization="Cardiology", clinic_address="FC Road, Shivajinagar, Pune 411005")
    )
    await db_session.commit()
    await client.patch("/api/v1/settings", json={"disclaimer_text": "Educational only."}, headers=headers)
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    assert ws["keyword_suggestions"][:2] == ["Cardiologist in Pune", "Cardiologist in Shivajinagar"]
    assert ws["source_line"] is None  # not from a news article: nothing to cite

    regenerated = await client.post(f"/api/v1/studio/projects/{project_id}/caption/regenerate", json={"language": "English"}, headers=headers)
    caption = regenerated.json()["content"]["English"]["caption"]
    assert "\n\n📍 Cardiologist in Pune | Cardiologist in Shivajinagar" in caption
    assert caption.endswith("\n\nEducational only.")  # the disclaimer still ends it


@pytest.mark.asyncio
async def test_caption_is_rewritten_around_the_doctors_own_keywords(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _studio(client, db_session, "ownkeywords@example.com")
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    await db_session.execute(update(Doctor).where(Doctor.id == body["doctor"]["id"]).values(specialization="Cardiology", clinic_address="Baner, Pune"))
    await db_session.commit()
    await client.post(f"/api/v1/studio/projects/{project_id}/variants", json={"language": "Hindi"}, headers=headers)

    response = await client.post(
        f"/api/v1/studio/projects/{project_id}/caption/regenerate",
        json={"language": "Hindi", "keywords": ["Heart clinic  Baner", "Cardiologist in Pune"]}, headers=headers,
    )
    assert response.status_code == 200
    caption = response.json()["content"]["Hindi"]["caption"]
    # Written around them (the mock says so), and they make the keywords line, in English.
    assert "See a Heart clinic Baner, Cardiologist in Pune near you. (Hindi)" in caption
    assert "📍 Heart clinic Baner | Cardiologist in Pune" in caption
    assert "Cardiologist in Baner" not in caption  # the profile's suggestions don't come back

    refused = await client.post(
        f"/api/v1/studio/projects/{project_id}/caption/regenerate", json={"language": "English", "keywords": ["पुणे डॉक्टर"]}, headers=headers
    )
    assert refused.status_code == 422
