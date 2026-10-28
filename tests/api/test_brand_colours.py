from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.settings import DEFAULT_BRAND_PREFERENCES
from app.services.brand_colours import chosen_colours, colour_name, with_colours
from app.services.providers.common import ImageSpec
from app.services.providers.image_generation.mock_provider import MockImageGenerationProvider
from tests.api.helpers import auth_headers, register_doctor, seed_plan_definitions


def test_only_colours_the_doctor_picked_count():
    assert chosen_colours(None) == []
    assert chosen_colours(dict(DEFAULT_BRAND_PREFERENCES)) == []  # the default palette isn't a choice
    brand = {
        **DEFAULT_BRAND_PREFERENCES,
        "brand_colors": ["#b42318", "#FFFFFF"],
        "brand_gradient": {"from_color": "#B42318", "to_color": "#7a1a12", "angle": 160},
        "brand_gradients": [{"from_color": "#B42318", "to_color": "#7A1A12", "angle": 160}, {"from_color": "#00ff00", "to_color": "#FFFFFF"}],
    }
    assert chosen_colours(brand) == ["#B42318", "#FFFFFF", "#7A1A12", "#00FF00"]
    assert chosen_colours({"brand_colors": ["not a colour"], "brand_gradient": {"from_color": "#0D519B", "to_color": "#78B833"}}) == [
        "#0D519B", "#78B833",
    ]


def test_colours_are_named_for_the_image_model():
    assert colour_name("#2A78C2") == "blue"
    assert colour_name("#0D519B") == "deep blue"
    assert colour_name("#78B833") == "green"
    assert colour_name("#B42318") == "red"
    assert colour_name("#FFFFFF") == "white"
    assert colour_name("#111928") == "near-black"
    spec = ImageSpec(subject="s", medical_context="m", visual_concept="v", style="soft photo", composition="c")
    assert with_colours(spec, []) is spec
    styled = with_colours(spec, ["#0D519B", "#78B833"]).style
    assert styled.startswith("soft photo. Colour palette: the clinic's brand colours only")
    assert "deep blue (#0D519B), green (#78B833)" in styled


class _Styles(MockImageGenerationProvider):
    styles: list[str] = []

    async def generate_images_from_specs(self, specs):
        _Styles.styles += [s.style for s in specs]
        return await super().generate_images_from_specs(specs)

    async def render_images(self, specs):
        _Styles.styles += [s.style for s in specs]
        return await super().render_images(specs)


async def _approve(client: AsyncClient, token: str) -> None:
    created = await client.post(
        "/api/v1/projects",
        json={"name": "Heart health", "topic": "Managing cholesterol", "content_type": "Carousel"},
        headers=auth_headers(token),
    )
    assert created.status_code == 201, created.text
    _Styles.styles = []
    with patch("app.api.v1.endpoints.projects.get_image_generation_provider", return_value=_Styles()):
        approved = await client.post(f"/api/v1/projects/{created.json()['id']}/strategy/approve", headers=auth_headers(token))
    assert approved.status_code == 200, approved.text
    assert _Styles.styles


@pytest.mark.asyncio
async def test_pictures_are_made_in_the_doctors_chosen_colours(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    token = (await register_doctor(client, email="colours@example.com"))["access_token"]
    saved = await client.patch(
        "/api/v1/settings",
        json={"brand_preferences": {**DEFAULT_BRAND_PREFERENCES, "brand_colors": ["#B42318", "#FFFFFF"]}},
        headers=auth_headers(token),
    )
    assert saved.status_code == 200, saved.text

    await _approve(client, token)
    assert all("red (#B42318), white (#FFFFFF)" in style for style in _Styles.styles)


@pytest.mark.asyncio
async def test_without_chosen_colours_pictures_are_left_as_they_were(client: AsyncClient, db_session: AsyncSession):
    await seed_plan_definitions(db_session)
    token = (await register_doctor(client, email="no-colours@example.com"))["access_token"]

    await _approve(client, token)
    assert not any("Colour palette" in style for style in _Styles.styles)
