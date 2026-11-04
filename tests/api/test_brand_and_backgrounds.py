"""Brand colours (sign-up and Settings), the project page's carousel background choice
(AI images or the brand gradient), the studio's "Regenerate background", and reel vs video
script lengths. Everything runs on the mock providers: nothing is really generated."""

from types import SimpleNamespace

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.usage import UsageQuota
from app.services.studio_design import brand_background
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions
from tests.api.test_studio_editor import _save_body, _studio

_BRAND = {
    "brand_colors": ["#0d519b", "#78B833", "#0D519B", "#F4F6F8"],
    "brand_gradient": {"from_color": "#0d519b", "to_color": "#2a78c2", "angle": 135},
}


async def _usage(db_session: AsyncSession, doctor_id: int) -> tuple[int, int]:
    await db_session.commit()  # see the API's committed rows, not this session's snapshot
    row = (await db_session.execute(select(UsageQuota).where(UsageQuota.doctor_id == doctor_id))).scalar_one()
    return row.credits_used, row.images_used


def _background_ids(slides: list[dict]) -> list[int | None]:
    return [(s.get("background_image") or {}).get("image_id") for s in slides]


# --- Brand colours ------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_sign_up_saves_the_colour_panel_into_brand_preferences(client: AsyncClient, db_session: AsyncSession):
    body = await register_doctor(client, email="brand@example.com", brand=_BRAND)
    headers = auth_headers(body["access_token"])

    brand = (await client.get("/api/v1/settings", headers=headers)).json()["brand_preferences"]
    # Upper-cased and de-duplicated; the other brand defaults are kept.
    assert brand["brand_colors"] == ["#0D519B", "#78B833", "#F4F6F8"]
    assert brand["brand_gradient"] == {"from_color": "#0D519B", "to_color": "#2A78C2", "angle": 135}
    assert brand["palette"] == "Navy / teal" and brand["watermark_position"] == "br"


@pytest.mark.asyncio
async def test_sign_up_without_colours_keeps_the_old_defaults(client: AsyncClient):
    body = await register_doctor(client, email="nobrand@example.com")
    brand = (await client.get("/api/v1/settings", headers=auth_headers(body["access_token"]))).json()["brand_preferences"]
    assert brand == {"palette": "Navy / teal", "typeface": "Sora + Manrope", "watermark_position": "br"}


@pytest.mark.parametrize(
    "brand",
    [
        {"brand_colors": ["#12345"]},
        {"brand_colors": ["blue"]},
        {"brand_colors": [f"#00000{i}" for i in range(9)]},
        {"brand_gradient": {"from_color": "#000000"}},
        {"brand_gradient": {"from_color": "#000000", "to_color": "#FFFFFF", "angle": 400}},
        {"brand_gradients": [{"from_color": "#000000", "to_color": "#00000"}]},
        {"brand_gradients": [{"from_color": "#000000", "to_color": f"#00000{i}"} for i in range(7)]},
    ],
)
@pytest.mark.asyncio
async def test_sign_up_rejects_bad_colours(client: AsyncClient, brand: dict):
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": "badbrand@example.com", "password": "Testpass123!", "name": "Dr Bad", "brand": brand},
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_settings_validate_brand_colours(client: AsyncClient):
    body = await register_doctor(client, email="brandsettings@example.com")
    headers = auth_headers(body["access_token"])
    current = (await client.get("/api/v1/settings", headers=headers)).json()["brand_preferences"]

    ok = await client.patch(
        "/api/v1/settings",
        json={"brand_preferences": {**current, "brand_colors": ["#abcdef", "#ABCDEF", "#111928"], "brand_gradient": None}},
        headers=headers,
    )
    assert ok.status_code == 200, ok.text
    brand = ok.json()["brand_preferences"]
    assert brand["brand_colors"] == ["#ABCDEF", "#111928"] and brand["brand_gradient"] is None
    assert brand["typeface"] == "Sora + Manrope"

    for bad in ({"brand_colors": ["#00000G"]}, {"brand_colors": [f"#00000{i}" for i in range(9)]},
                {"brand_gradient": {"from_color": "#000000"}}):
        response = await client.patch("/api/v1/settings", json={"brand_preferences": {**current, **bad}}, headers=headers)
        assert response.status_code == 400, bad
    # Brand preferences without colours still save as before.
    plain = await client.patch("/api/v1/settings", json={"brand_preferences": {**current, "typeface": "Manrope only"}}, headers=headers)
    assert plain.status_code == 200


@pytest.mark.parametrize(
    "brand, expected",
    [
        (_BRAND, ("#0D519B", "#2A78C2", 135)),
        ({"brand_colors": ["#0D519B", "#78B833", "#FFFFFF"]}, ("#0D519B", "#78B833", 160)),
        ({"brand_colors": ["#FFFFFF"]}, ("#FFFFFF", "#A6A6A6", 160)),  # one colour into a deeper shade
        ({"palette": "Navy / green"}, ("#0D519B", "#78B833", 160)),
        ({}, ("#0D519B", "#0E9F9A", 160)),
        (None, ("#0D519B", "#0E9F9A", 160)),
        ({"brand_colors": ["nonsense"], "palette": "Monochrome"}, ("#111928", "#667085", 160)),  # never fails a draw
        ({"brand_colors": ["nonsense"], "brand_gradient": _BRAND["brand_gradient"]}, ("#0D519B", "#2A78C2", 135)),
        ({"brand_colors": ["#0A0A0A"]}, ("#0A0A0A", "#070707", 160)),  # 6.5 rounds up, as in the browser
    ],
)
def test_brand_background_resolution(brand, expected):
    g = brand_background(brand)
    assert (g.kind, g.from_color, g.to_color, g.angle) == ("gradient", *expected)


@pytest.mark.asyncio
async def test_sign_up_keeps_several_gradients_and_the_main_one_draws_carousels(client: AsyncClient):
    gradients = [
        {"from_color": "#0d519b", "to_color": "#2a78c2", "angle": 135},
        {"from_color": "#0D519B", "to_color": "#E0457B"},
        {"from_color": "#0D519B", "to_color": "#2A78C2", "angle": 135},  # a repeat of the first
    ]
    body = await register_doctor(
        client, email="gradients@example.com",
        brand={"brand_colors": ["#0D519B"], "brand_gradient": gradients[0], "brand_gradients": gradients},
    )
    headers = auth_headers(body["access_token"])
    brand = (await client.get("/api/v1/settings", headers=headers)).json()["brand_preferences"]
    assert brand["brand_gradients"] == [
        {"from_color": "#0D519B", "to_color": "#2A78C2", "angle": 135},
        {"from_color": "#0D519B", "to_color": "#E0457B", "angle": 160},
    ]
    assert brand_background(brand).to_color == "#2A78C2"  # the main gradient

    # Settings edits only the main gradient; the others stay.
    saved = await client.patch(
        "/api/v1/settings",
        json={"brand_preferences": {**brand, "brand_gradient": {"from_color": "#111928", "to_color": "#667085"}}},
        headers=headers,
    )
    assert saved.status_code == 200, saved.text
    assert len(saved.json()["brand_preferences"]["brand_gradients"]) == 2
    bad = await client.patch(
        "/api/v1/settings",
        json={"brand_preferences": {**brand, "brand_gradients": [{"from_color": "red", "to_color": "#000000"}]}},
        headers=headers,
    )
    assert bad.status_code == 400


# --- Project page: AI images or brand gradient ----------------------------------------------

@pytest.mark.asyncio
async def test_gradient_takes_photos_off_and_uses_the_brand_gradient(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _studio(client, db_session, "gradient@example.com")
    await client.patch(
        "/api/v1/settings", json={"brand_preferences": {"palette": "Navy / teal", "watermark_position": "br", **_BRAND}},
        headers=headers,
    )
    before = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    assert all(_background_ids(before["content"]["English"]["slides"]))  # AI backgrounds from generation
    font = before["design"]["font_family"]
    usage_before = await _usage(db_session, body["doctor"]["id"])

    response = await client.post(f"/api/v1/projects/{project_id}/carousel/background", json={"mode": "gradient"}, headers=headers)
    assert response.status_code == 200, response.text
    carousel = next(a for a in response.json()["assets"] if a["key"] == "carousel")
    assert _background_ids(carousel["content"]["slides"]) == [None] * len(carousel["content"]["slides"])
    # The words are untouched.
    assert [s["heading"] for s in carousel["content"]["slides"]] == [s["heading"] for s in before["content"]["English"]["slides"]]

    after = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    assert after["design"]["background"] == {"kind": "gradient", "from_color": "#0D519B", "to_color": "#2A78C2", "angle": 135}
    assert after["design"]["font_family"] == font  # the rest of the design is kept
    # The AI pictures are kept, so switching back to images can show them again.
    old_ids = _background_ids(before["content"]["English"]["slides"])
    assert [b["image_id"] for b in carousel["content"]["saved_backgrounds"]] == old_ids
    assert {i["id"] for i in after["background_images"] if i["generated"]} == set(old_ids)
    assert await _usage(db_session, body["doctor"]["id"]) == usage_before  # free


async def _pick(client: AsyncClient, project_id: int, mode: str, headers: dict):
    return await client.post(f"/api/v1/projects/{project_id}/carousel/background", json={"mode": mode}, headers=headers)


def _carousel(response) -> dict:
    return next(a for a in response.json()["assets"] if a["key"] == "carousel")["content"]


@pytest.mark.asyncio
async def test_switching_back_to_images_shows_the_same_pictures_for_free(client: AsyncClient, db_session: AsyncSession):
    from tests.api.test_studio_editor import _set_tier
    from app.models.enums import PlanTier

    headers, project_id, body = await _studio(client, db_session, "restore@example.com")
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    await client.post(f"/api/v1/studio/projects/{project_id}/variants", json={"language": "Hindi"}, headers=headers)
    before = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    layout = [s["background_image"] for s in before["content"]["English"]["slides"]]
    usage = await _usage(db_session, body["doctor"]["id"])

    # Gradient, gradient again (nothing to lose), then back to the pictures.
    assert (await _pick(client, project_id, "gradient", headers)).status_code == 200
    assert (await _pick(client, project_id, "gradient", headers)).status_code == 200
    response = await _pick(client, project_id, "restore", headers)
    assert response.status_code == 200, response.text
    content = _carousel(response)
    assert [s["background_image"] for s in content["slides"]] == layout  # the very same pictures, same parts
    assert "saved_backgrounds" not in content
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    assert [s.get("background_image") for s in ws["content"]["Hindi"]["slides"]] == layout  # every language
    assert await _usage(db_session, body["doctor"]["id"]) == usage  # nothing generated, nothing spent

    # Nothing left to restore while the pictures are on the slides.
    response = await _pick(client, project_id, "restore", headers)
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_new_images_replace_the_kept_ones(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _studio(client, db_session, "replace@example.com")
    before = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    old_ids = set(_background_ids(before["content"]["English"]["slides"]))

    await _pick(client, project_id, "gradient", headers)
    response = await _pick(client, project_id, "image", headers)  # "Generate new background images"
    content = _carousel(response)
    new_ids = set(_background_ids(content["slides"]))
    assert all(new_ids) and not new_ids & old_ids and "saved_backgrounds" not in content
    library = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()["background_images"]
    assert {i["id"] for i in library if i["generated"]} == new_ids  # the old pictures are cleared now
    assert (await _pick(client, project_id, "restore", headers)).status_code == 409


@pytest.mark.asyncio
async def test_edits_on_the_gradient_keep_the_pictures_to_switch_back_to(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _studio(client, db_session, "keepedit@example.com")
    before = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    layout = [s["background_image"] for s in before["content"]["English"]["slides"]]
    await _pick(client, project_id, "gradient", headers)

    # A studio save of new words on the gradient...
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    slides = [{**s, "heading": f"Edited {i}"} for i, s in enumerate(ws["content"]["English"]["slides"])]
    saved = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=slides), headers=headers)
    assert saved.status_code == 200, saved.text
    # ...and a manual edit that tries to slip in its own saved pictures (ignored).
    project = (await client.get(f"/api/v1/projects/{project_id}", headers=headers)).json()
    content = next(a for a in project["assets"] if a["key"] == "carousel")["content"]
    patched = await client.patch(
        f"/api/v1/projects/{project_id}/assets/carousel",
        json={"content": {**content, "saved_backgrounds": [{"image_id": 999999, "span": 1, "part": 0}]}}, headers=headers,
    )
    assert patched.status_code == 200

    response = await _pick(client, project_id, "restore", headers)
    assert response.status_code == 200, response.text
    content = _carousel(response)
    assert [s["background_image"] for s in content["slides"]] == layout
    assert [s["heading"] for s in content["slides"]] == [f"Edited {i}" for i in range(len(layout))]  # edits stay


@pytest.mark.asyncio
async def test_image_mode_renders_new_backgrounds_behind_the_same_words(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _studio(client, db_session, "images@example.com")
    before = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    old_slides = before["content"]["English"]["slides"]
    old_ids = set(_background_ids(old_slides))
    credits, images = await _usage(db_session, body["doctor"]["id"])

    # Switch to the gradient first, then back to images: the photos come back as new ones.
    await client.post(f"/api/v1/projects/{project_id}/carousel/background", json={"mode": "gradient"}, headers=headers)
    response = await client.post(f"/api/v1/projects/{project_id}/carousel/background", json={"mode": "image"}, headers=headers)
    assert response.status_code == 200, response.text
    slides = next(a for a in response.json()["assets"] if a["key"] == "carousel")["content"]["slides"]
    new_ids = _background_ids(slides)
    assert all(new_ids) and not set(new_ids) & old_ids
    assert [(s["heading"], s["body"]) for s in slides] == [(s["heading"], s["body"]) for s in old_slides]
    # A 4-slide carousel is one panorama across all four slides.
    assert [s["background_image"]["part"] for s in slides] == [0, 1, 2, 3]
    assert await _usage(db_session, body["doctor"]["id"]) == (credits + 2, images + 1)

    library = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()["background_images"]
    assert {i["id"] for i in library if i["generated"]} == set(new_ids)


@pytest.mark.asyncio
async def test_background_choice_applies_to_every_language_and_reopens_review(client: AsyncClient, db_session: AsyncSession):
    from tests.api.test_studio_editor import _set_tier
    from app.models.enums import PlanTier

    headers, project_id, body = await _studio(client, db_session, "bglang@example.com")
    await _set_tier(db_session, body["doctor"]["id"], PlanTier.PRO)
    await client.post(f"/api/v1/studio/projects/{project_id}/variants", json={"language": "Hindi"}, headers=headers)
    assert (await client.post(f"/api/v1/projects/{project_id}/review", json={"reviewed": True}, headers=headers)).status_code == 200
    assert (await client.post(f"/api/v1/projects/{project_id}/approve", headers=headers)).status_code == 200

    response = await client.post(f"/api/v1/projects/{project_id}/carousel/background", json={"mode": "image"}, headers=headers)
    assert response.status_code == 200 and response.json()["status"] == "In Review"
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    english, hindi = ws["content"]["English"]["slides"], ws["content"]["Hindi"]["slides"]
    assert _background_ids(hindi) == _background_ids(english)
    assert all(s["heading"].startswith("[Hindi] ") for s in hindi)  # the Hindi words stay

    await client.post(f"/api/v1/projects/{project_id}/carousel/background", json={"mode": "gradient"}, headers=headers)
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    assert _background_ids(ws["content"]["Hindi"]["slides"]) == [None] * len(hindi)


@pytest.mark.asyncio
async def test_background_choice_needs_a_carousel_and_a_known_mode(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, _ = await _studio(client, db_session, "bgnone@example.com", approve=False)
    response = await client.post(f"/api/v1/projects/{project_id}/carousel/background", json={"mode": "image"}, headers=headers)
    assert response.status_code == 409
    response = await client.post(f"/api/v1/projects/{project_id}/carousel/background", json={"mode": "photo"}, headers=headers)
    assert response.status_code == 422
    response = await client.post("/api/v1/projects/999999/carousel/background", json={"mode": "gradient"}, headers=headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_image_mode_is_refused_without_quota(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _studio(client, db_session, "bgquota@example.com")
    await db_session.commit()
    quota = (await db_session.execute(select(UsageQuota).where(UsageQuota.doctor_id == body["doctor"]["id"]))).scalar_one()
    quota.images_used = 30  # the FREE plan's monthly images
    await db_session.commit()
    before = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()

    response = await client.post(f"/api/v1/projects/{project_id}/carousel/background", json={"mode": "image"}, headers=headers)
    assert response.status_code == 402
    after = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    assert after["content"] == before["content"]  # nothing changed
    # The gradient costs nothing, so it still works.
    response = await client.post(f"/api/v1/projects/{project_id}/carousel/background", json={"mode": "gradient"}, headers=headers)
    assert response.status_code == 200


# --- Studio: Regenerate background ----------------------------------------------------------

@pytest.mark.asyncio
async def test_studio_regenerates_backgrounds_for_the_draft_without_saving(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _studio(client, db_session, "regen@example.com")
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    saved = ws["content"]["English"]["slides"]
    old_ids = _background_ids(saved)
    credits, images = await _usage(db_session, body["doctor"]["id"])

    # An unsaved draft with a fifth slide: the new backgrounds are designed for five slides.
    draft = [*saved, {"heading": "Bring the log to your next visit", "body": ""}]
    response = await client.post(
        f"/api/v1/studio/projects/{project_id}/backgrounds/regenerate",
        json={"language": "English", "slides": draft}, headers=headers,
    )
    assert response.status_code == 200, response.text
    out = response.json()
    layout = out["slide_backgrounds"]
    assert len(layout) == 5
    assert [(b["span"], b["part"]) for b in layout] == [(3, 0), (3, 1), (3, 2), (2, 0), (2, 1)]  # 5 -> 3 + 2
    new_ids = {b["image_id"] for b in layout}
    library = {i["id"] for i in out["workspace"]["background_images"]}
    assert new_ids <= library and set(old_ids) <= library  # the draft still shows the old ones
    # Nothing saved yet: the saved slides keep their backgrounds and count.
    assert _background_ids(out["workspace"]["content"]["English"]["slides"]) == old_ids
    assert await _usage(db_session, body["doctor"]["id"]) == (credits + 2, images + 1)

    # Save applies them, like any studio edit.
    slides = [{**s, "background_image": b} for s, b in zip(draft, layout)]
    saved_ws = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=slides), headers=headers)
    assert saved_ws.status_code == 200, saved_ws.text
    assert _background_ids(saved_ws.json()["content"]["English"]["slides"]) == [b["image_id"] for b in layout]


@pytest.mark.asyncio
async def test_studio_regenerate_clears_only_unused_ai_backgrounds(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, _ = await _studio(client, db_session, "regenprune@example.com")
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    slides = ws["content"]["English"]["slides"]
    saved_ids = set(_background_ids(slides))
    url = f"/api/v1/studio/projects/{project_id}/backgrounds/regenerate"

    first = (await client.post(url, json={"language": "English", "slides": slides}, headers=headers)).json()
    first_ids = {b["image_id"] for b in first["slide_backgrounds"]}
    # The draft now shows the first batch (unsaved); regenerating again must keep it, and the saved one.
    draft = [{**s, "background_image": b} for s, b in zip(slides, first["slide_backgrounds"])]
    second = (await client.post(url, json={"language": "English", "slides": draft}, headers=headers)).json()
    second_ids = {b["image_id"] for b in second["slide_backgrounds"]}
    generated = {i["id"] for i in second["workspace"]["background_images"] if i["generated"]}
    assert generated == saved_ids | first_ids | second_ids

    # A third time with the draft back on the saved backgrounds: the two unsaved batches go.
    third = (await client.post(url, json={"language": "English", "slides": slides}, headers=headers)).json()
    third_ids = {b["image_id"] for b in third["slide_backgrounds"]}
    generated = {i["id"] for i in third["workspace"]["background_images"] if i["generated"]}
    assert generated == saved_ids | third_ids


@pytest.mark.asyncio
async def test_studio_regenerate_validates_and_is_web_only(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _studio(client, db_session, "regenbad@example.com")
    url = f"/api/v1/studio/projects/{project_id}/backgrounds/regenerate"
    assert (await client.post(url, json={"language": "English", "slides": []}, headers=headers)).status_code == 422
    assert (await client.post(url, json={"language": "English", "slides": [{"heading": "x"}] * 11}, headers=headers)).status_code == 422
    mobile = auth_headers(body["access_token"])  # signed in from the test client, not a browser
    assert (await client.post(url, json={"language": "English", "slides": [{"heading": "x"}]}, headers=mobile)).status_code == 403

    unapproved = (await client.post(
        "/api/v1/projects", json={"name": "New", "topic": "Sleep", "content_type": "Carousel"}, headers=headers
    )).json()["id"]
    url2 = f"/api/v1/studio/projects/{unapproved}/backgrounds/regenerate"
    assert (await client.post(url2, json={"language": "English", "slides": [{"heading": "x"}]}, headers=headers)).status_code == 409


# --- Reel vs video script -----------------------------------------------------------------

def _beats(project: dict, key: str) -> list[dict]:
    return next(a for a in project["assets"] if a["key"] == key)["content"]["beats"]


def _last_second(beats: list[dict]) -> int:
    return int(beats[-1]["t"].split("-")[1].rstrip("s"))


@pytest.mark.asyncio
async def test_video_script_is_longer_than_the_reel(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email="scripts@example.com")
    headers = auth_headers(body["access_token"])
    project = (await client.post(
        "/api/v1/projects", json={"name": "All", "topic": "Blood pressure basics", "content_type": "All"}, headers=headers
    )).json()
    generated = (await client.post(f"/api/v1/projects/{project['id']}/strategy/approve", headers=headers)).json()

    reel, script = _beats(generated, "reel"), _beats(generated, "script")
    assert len(reel) == 5 and _last_second(reel) == 60  # a reel runs one minute at most
    assert len(script) == 7 and _last_second(script) >= 75
    assert sum(len(b["text"].split()) for b in script) > sum(len(b["text"].split()) for b in reel)

    for key, count in (("script", 7), ("reel", 5)):
        regenerated = await client.post(f"/api/v1/projects/{project['id']}/assets/{key}/regenerate", headers=headers)
        assert regenerated.status_code == 200
        assert len(_beats(regenerated.json(), key)) == count


def test_default_design_comes_from_the_shared_service():
    from app.services.studio_design import default_design

    design = default_design(SimpleNamespace(id=1), SimpleNamespace(brand_preferences={"watermark_position": "tl"}))
    assert design.logo_position == "tl" and design.photo_position == "br" and design.background.kind == "template"
