"""Designed carousel templates: content is made in the template's own slide layouts, its
pictures sit in their boxes at the boxes' shape, the background can be the template's look,
an AI image or the brand colours (and back, without touching the pictures), and one slide's
picture can be made again on its own. Mock providers only: nothing is really generated."""

from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ContentType, PlanTier
from app.models.template import Template
from app.models.usage import UsageQuota
from app.services.carousel_templates import TEMPLATES, get_template, layout_order, template_brief, template_slides_schema
from app.services.providers.image_generation.mock_provider import MockImageGenerationProvider
from tests.api.helpers import register_doctor, seed_plan_definitions
from tests.api.test_studio_editor import _save_body, _set_tier, _web


async def _designed(db_session: AsyncSession, key: str) -> int:
    t = TEMPLATES[key]
    row = Template(name=t.name, category=ContentType.CAROUSEL, required_tier=t.tier, description=t.description, layout=key)
    db_session.add(row)
    await db_session.commit()
    return row.id


async def _project(client, db_session, email, key="vitals", content_type="Carousel", approve=True, tier=None, slide_count=None):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email=email)
    if tier:
        await _set_tier(db_session, body["doctor"]["id"], tier)
    headers = await _web(client, email)
    template_id = await _designed(db_session, key)
    response = await client.post(
        "/api/v1/projects",
        json={"name": "BP", "topic": "Blood pressure basics", "content_type": content_type, "template_id": template_id,
              **({"slide_count": slide_count} if slide_count else {})},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    project_id = response.json()["id"]
    if approve:
        assert (await client.post(f"/api/v1/projects/{project_id}/strategy/approve", headers=headers)).status_code == 200
    return headers, project_id, body


def _carousel(project: dict) -> dict:
    return next(a for a in project["assets"] if a["key"] == "carousel")["content"]


def _pictures(slides: list[dict]) -> list[int | None]:
    return [((s.get("template") or {}).get("image") or {}).get("image_id") for s in slides]


async def _usage(db_session, doctor_id):
    await db_session.commit()
    row = (await db_session.execute(select(UsageQuota).where(UsageQuota.doctor_id == doctor_id))).scalar_one()
    return row.credits_used, row.images_used


class _Images(MockImageGenerationProvider):
    def __init__(self):
        self.aspects: list[str] = []

    async def render_images(self, specs):
        self.aspects += [s.aspect_ratio for s in specs]
        return await super().render_images(specs)


# --- Making content in a template ----------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("key", list(TEMPLATES))
async def test_content_is_made_in_the_templates_own_layouts(client: AsyncClient, db_session: AsyncSession, key: str):
    images = _Images()
    tier = TEMPLATES[key].tier if TEMPLATES[key].tier != PlanTier.FREE else None
    with patch("app.api.v1.endpoints.projects.get_image_generation_provider", return_value=images):
        headers, project_id, _ = await _project(client, db_session, f"tpl-{key}@example.com", key=key, tier=tier)
    project = (await client.get(f"/api/v1/projects/{project_id}", headers=headers)).json()
    template = TEMPLATES[key]

    assert project["template_layout"] == key
    slides = _carousel(project)["slides"]
    assert len(slides) == len(template.slides)
    for slide, layout in zip(slides, template.slides):
        fields = slide["template"]
        assert slide["heading"] == fields["title"] and slide["body"] == fields.get("body", "")
        assert all(fields[t.name] for t in layout.fields)  # every layout field is filled
        if layout.items:
            assert len(fields["items"]) == layout.items.count
            if layout.items.points:
                assert all(len(item["points"]) == layout.items.points for item in fields["items"])
        for lst in layout.lists:
            assert len(fields[lst.name]) == lst.count
        assert "background_image" not in slide  # the template's own look: no background photo
    # A picture in every picture box, rendered at that box's shape, and nowhere else.
    expected = [aspect for _, aspect in template.image_slots]
    assert images.aspects == expected
    pictures = _pictures(slides)
    assert [p is not None for p in pictures] == [bool(layout.image) for layout in template.slides]

    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    assert ws["template_layout"] == key and ws["design"]["background"] == {"kind": "template"}
    assert [t["layout"] for t in ws["templates"]] == [key]  # only its own template on offer
    library = {i["id"] for i in ws["background_images"]}
    assert {p for p in pictures if p} <= library


def test_more_slides_repeat_the_middle_layouts_and_fewer_drop_them():
    assert layout_order(4, None) == [0, 1, 2, 3]
    assert layout_order(4, 4) == [0, 1, 2, 3]
    assert layout_order(4, 7) == [0, 1, 2, 1, 2, 1, 3]  # cover, middles in turn, closing
    assert layout_order(4, 3) == [0, 1, 3]
    assert layout_order(4, 2) == [0, 3]
    assert layout_order(7, 10) == [0, 1, 2, 3, 4, 5, 1, 2, 3, 6]
    warm = get_template("warm", 6)
    assert len(warm.slides) == 6 and warm.slides[3] == TEMPLATES["warm"].slides[1]
    brief = template_brief(warm)
    assert "exactly 6 slides" in brief and "Slide 4 - the same layout as slide 2" in brief
    assert list(template_slides_schema(warm)["properties"]) == [f"slide_{i}" for i in range(1, 7)]


@pytest.mark.asyncio
async def test_a_longer_template_carousel_reuses_its_slides(client: AsyncClient, db_session: AsyncSession):
    images = _Images()
    with patch("app.api.v1.endpoints.projects.get_image_generation_provider", return_value=images):
        headers, project_id, _ = await _project(client, db_session, "tpl-long@example.com", key="vitals", slide_count=7)
    project = (await client.get(f"/api/v1/projects/{project_id}", headers=headers)).json()
    slides = _carousel(project)["slides"]
    assert project["slide_count"] == 7
    assert [s["template"]["layout"] for s in slides] == [0, 1, 2, 1, 2, 1, 3]
    assert all(s["template"]["title"] for s in slides)
    sized = get_template("vitals", 7)
    assert images.aspects == [aspect for _, aspect in sized.image_slots]
    # The studio keeps the seven slides on save.
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    response = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws), headers=headers)
    assert response.status_code == 200, response.text
    assert [s["template"]["layout"] for s in response.json()["content"]["English"]["slides"]] == [0, 1, 2, 1, 2, 1, 3]


def test_the_prompt_names_every_field_and_limit():
    brief = template_brief(TEMPLATES["warm"])
    assert 'the "Warm Explainer" template: exactly 4 slides' in brief
    assert "flow: exactly 3 items, each under 16 characters" in brief
    assert "items: exactly 6, six signs or symptoms" in brief
    schema = template_slides_schema(TEMPLATES["pastel"])
    assert list(schema["properties"]) == ["slide_1", "slide_2", "slide_3", "slide_4"]
    assert "points" in schema["properties"]["slide_3"]["properties"]["items"]["items"]["properties"]


@pytest.mark.asyncio
async def test_a_template_needs_carousel_content_and_its_plan(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    await register_doctor(client, email="tplrules@example.com")
    headers = await _web(client, "tplrules@example.com")
    vitals, guide = await _designed(db_session, "vitals"), await _designed(db_session, "guide")

    reel = await client.post("/api/v1/projects", json={"name": "x", "topic": "x", "content_type": "Reel content",
                                                       "template_id": vitals}, headers=headers)
    assert reel.status_code in (400, 422)
    pro = await client.post("/api/v1/projects", json={"name": "x", "topic": "x", "content_type": "Carousel",
                                                      "template_id": guide}, headers=headers)
    assert pro.status_code == 403  # Health Guide is a PRO template
    everything = await client.post("/api/v1/projects", json={"name": "x", "topic": "x", "content_type": "All",
                                                             "template_id": vitals}, headers=headers)
    assert everything.status_code == 201


@pytest.mark.asyncio
async def test_the_library_offers_the_designs_not_retired_entries(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    body = await register_doctor(client, email="library@example.com")
    for key in TEMPLATES:
        await _designed(db_session, key)
    db_session.add(Template(name="Old carousel", category=ContentType.CAROUSEL, required_tier=PlanTier.FREE,
                            description="-", active=False))
    await db_session.commit()
    templates = (await client.get("/api/v1/templates", headers={"Authorization": f"Bearer {body['access_token']}"})).json()
    carousels = [t for t in templates if t["category"] == "Carousel"]
    assert [t["layout"] for t in carousels] == list(TEMPLATES)
    assert [t["unlocked"] for t in carousels] == [t.tier == PlanTier.FREE for t in TEMPLATES.values()]  # a FREE doctor


# --- Background: the template, an AI image or the brand colours -------------------------------

async def _pick(client, project_id, mode, headers):
    response = await client.post(f"/api/v1/projects/{project_id}/carousel/background", json={"mode": mode}, headers=headers)
    assert response.status_code == 200, response.text
    return _carousel(response.json())


@pytest.mark.asyncio
async def test_switching_looks_never_touches_the_pictures(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, body = await _project(client, db_session, "looks@example.com")
    pictures = _pictures(_carousel((await client.get(f"/api/v1/projects/{project_id}", headers=headers)).json())["slides"])
    design = lambda: client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)  # noqa: E731

    brand = await _pick(client, project_id, "gradient", headers)
    assert _pictures(brand["slides"]) == pictures
    assert (await design()).json()["design"]["background"]["kind"] == "gradient"

    credits, images = await _usage(db_session, body["doctor"]["id"])
    photo = await _pick(client, project_id, "image", headers)  # AI backgrounds behind the template
    backgrounds = [s["background_image"]["image_id"] for s in photo["slides"]]
    assert all(backgrounds) and _pictures(photo["slides"]) == pictures
    assert await _usage(db_session, body["doctor"]["id"]) == (credits + 2, images + 1)

    back = await _pick(client, project_id, "template", headers)  # the template's own look again
    assert not any(s.get("background_image") for s in back["slides"]) and _pictures(back["slides"]) == pictures
    ws = (await design()).json()
    assert ws["design"]["background"] == {"kind": "template"}
    assert {i["id"] for i in ws["background_images"]} >= set(backgrounds) | {p for p in pictures if p}

    again = await _pick(client, project_id, "restore", headers)  # the same backgrounds, for free
    assert [s["background_image"]["image_id"] for s in again["slides"]] == backgrounds
    assert await _usage(db_session, body["doctor"]["id"]) == (credits + 2, images + 1)


@pytest.mark.asyncio
async def test_only_a_template_carousel_has_a_template_look(client: AsyncClient, db_session: AsyncSession):
    from tests.api.test_studio_editor import _studio

    headers, project_id, _ = await _studio(client, db_session, "plainlook@example.com")
    response = await client.post(f"/api/v1/projects/{project_id}/carousel/background", json={"mode": "template"}, headers=headers)
    assert response.status_code == 409


# --- Editing in the studio ---------------------------------------------------------------

@pytest.mark.asyncio
async def test_every_field_is_editable_and_saved(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, _ = await _project(client, db_session, "edit@example.com")
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    slides = ws["content"]["English"]["slides"]
    slides[0]["template"]["title"] = "Your numbers, made simple"
    slides[0]["template"]["items"][1]["value"] = "118/76"
    slides[2]["template"]["note"] = "Edited footer"

    saved = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=slides), headers=headers)
    assert saved.status_code == 200, saved.text
    after = saved.json()["content"]["English"]["slides"]
    assert after[0]["heading"] == "Your numbers, made simple"  # the plain heading mirrors the title
    assert after[0]["template"]["items"][1]["value"] == "118/76" and after[2]["template"]["note"] == "Edited footer"
    assert _pictures(after) == _pictures(slides)

    # The layout's slides stay; pictures must be the project's; the template can't be swapped.
    assert (await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=slides[:3]),
                             headers=headers)).status_code == 400
    stranger = [{**s} for s in slides]
    stranger[0] = {**slides[0], "template": {**slides[0]["template"], "image": {"image_id": 999999}}}
    assert (await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=stranger),
                             headers=headers)).status_code == 404
    other = await _designed(db_session, "warm")
    assert (await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=slides, template_id=other),
                             headers=headers)).status_code == 409


@pytest.mark.asyncio
async def test_regenerating_one_picture_changes_only_that_one(client: AsyncClient, db_session: AsyncSession):
    images = _Images()
    headers, project_id, body = await _project(client, db_session, "pic@example.com")
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    slides = ws["content"]["English"]["slides"]
    before = _pictures(slides)
    slides[1]["template"]["title"] = "Unsaved new words"
    credits, used = await _usage(db_session, body["doctor"]["id"])

    with patch("app.api.v1.endpoints.studio.get_image_generation_provider", return_value=images):
        response = await client.post(
            f"/api/v1/studio/projects/{project_id}/pictures/regenerate",
            json={"language": "English", "slides": slides, "slide_index": 1}, headers=headers,
        )
    assert response.status_code == 200, response.text
    out = response.json()
    new_id = out["image"]["image_id"]
    assert new_id not in before and new_id in {i["id"] for i in out["workspace"]["background_images"]}
    assert images.aspects == ["3:4"]  # the Vital Signs steps slide's box shape
    assert await _usage(db_session, body["doctor"]["id"]) == (credits + 1, used + 1)
    # Nothing is saved until Save: the slides and every other picture are as they were.
    assert _pictures(out["workspace"]["content"]["English"]["slides"]) == before

    # A slide with no picture box, and a plain carousel, have nothing to regenerate.
    bad = await client.post(f"/api/v1/studio/projects/{project_id}/pictures/regenerate",
                            json={"language": "English", "slides": slides, "slide_index": 2}, headers=headers)
    assert bad.status_code == 400


@pytest.mark.asyncio
async def test_a_plain_carousel_has_no_pictures_to_regenerate(client: AsyncClient, db_session: AsyncSession):
    from tests.api.test_studio_editor import _studio

    headers, project_id, _ = await _studio(client, db_session, "plainpic@example.com")
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    response = await client.post(
        f"/api/v1/studio/projects/{project_id}/pictures/regenerate",
        json={"language": "English", "slides": ws["content"]["English"]["slides"], "slide_index": 0}, headers=headers,
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_a_language_version_keeps_the_layout_and_the_pictures(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, _ = await _project(client, db_session, "tpltrans@example.com", tier=PlanTier.PRO)
    response = await client.post(f"/api/v1/studio/projects/{project_id}/variants", json={"language": "Hindi"}, headers=headers)
    assert response.status_code == 200, response.text
    content = response.json()["content"]
    english, hindi = content["English"]["slides"], content["Hindi"]["slides"]
    assert _pictures(hindi) == _pictures(english)
    # Written in Hindi by the content model (the mock tags its copy), in the same template.
    assert len(hindi) == len(english)
    assert hindi[0]["template"]["title"].startswith("[Hindi] ")
    assert hindi[0]["template"]["items"][0]["label"].startswith("[Hindi")  # a short field, cut to its length
    assert hindi[0]["heading"] == hindi[0]["template"]["title"]


@pytest.mark.asyncio
async def test_regenerating_the_carousel_stays_in_the_template(client: AsyncClient, db_session: AsyncSession):
    headers, project_id, _ = await _project(client, db_session, "tplregen@example.com")
    old = _pictures(_carousel((await client.get(f"/api/v1/projects/{project_id}", headers=headers)).json())["slides"])

    response = await client.post(f"/api/v1/projects/{project_id}/assets/carousel/regenerate", headers=headers)
    assert response.status_code == 200, response.text
    slides = _carousel(response.json())["slides"]
    new = _pictures(slides)
    assert all("template" in s for s in slides) and len(slides) == 4
    assert [p is not None for p in new] == [p is not None for p in old] and not set(filter(None, new)) & set(filter(None, old))
    library = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()["background_images"]
    assert {i["id"] for i in library if i["generated"]} == set(filter(None, new))  # the old pictures are cleared


@pytest.mark.asyncio
async def test_moved_design_elements_stay_with_the_template_slides_and_its_languages(
    client: AsyncClient, db_session: AsyncSession,
):
    headers, project_id, _ = await _project(client, db_session, "tplelements@example.com", tier=PlanTier.PRO)
    ws = (await client.get(f"/api/v1/studio/projects/{project_id}", headers=headers)).json()
    slides = ws["content"]["English"]["slides"]
    slides[1]["elements"] = {"accent-bar": {"dx": -20, "dy": 15, "scale": 0.5, "hidden": False, "color": "#B42318", "text": None, "font": None, "size": None}}

    saved = await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=slides), headers=headers)
    assert saved.status_code == 200, saved.text
    assert saved.json()["content"]["English"]["slides"][1]["elements"] == slides[1]["elements"]
    # The template keeps its slide count, elements or not.
    assert (await client.put(f"/api/v1/studio/projects/{project_id}", json=_save_body(ws, slides=slides[:-1]),
                             headers=headers)).status_code == 400

    hindi = await client.post(f"/api/v1/studio/projects/{project_id}/variants", json={"language": "Hindi"}, headers=headers)
    assert hindi.status_code == 200, hindi.text
    hindi_slides = hindi.json()["content"]["Hindi"]["slides"]
    assert hindi_slides[1]["elements"] == slides[1]["elements"]
    assert _pictures(hindi_slides) == _pictures(slides)
