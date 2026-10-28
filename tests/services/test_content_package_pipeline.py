import pytest

from app.models.enums import AssetKey
from app.services.content_package_pipeline import generate_project_content
from app.services.providers.content_generation.mock_provider import MockContentGenerationProvider
from app.services.providers.image_generation.mock_provider import MockImageGenerationProvider
from app.services.providers.news.mock_provider import MockNewsProvider


@pytest.mark.asyncio
async def test_generate_weekly_plan_picks_from_given_articles_not_invented():
    articles = await MockNewsProvider().fetch_health_topics("Cardiology", count=10)
    assignments = await MockContentGenerationProvider().generate_weekly_plan(articles, "Cardiology", day_count=7)

    assert len(assignments) == 7
    for a in assignments:
        assert 0 <= a.source_index < len(articles)
        # the label must trace back to a real article, never a free invention
        assert a.label == articles[a.source_index].title[:60]


@pytest.mark.asyncio
async def test_generate_content_package_returns_all_asset_content():
    package = await MockContentGenerationProvider().generate_content_package(
        topic="Reading your lipid profile",
        content_type="Carousel",
        audience="Patients (general)",
        tone="Educational",
        language="English",
    )
    assert package.caption
    assert len(package.hashtags) >= 1
    assert len(package.reel_script["beats"]) == 5 and len(package.video_script["beats"]) == 7
    assert len(package.carousel_slides) == 4 and len(package.carousel_image_specs) == 1
    assert len(package.generic_image_specs) == 4
    assert package.post_image_spec.subject and package.post_heading and package.post_body


@pytest.mark.asyncio
async def test_generate_project_content_makes_one_combined_image_batch_and_splits_correctly():
    content_by_key, carousel = await generate_project_content(
        content_provider=MockContentGenerationProvider(),
        image_provider=MockImageGenerationProvider(),
        topic="Blood pressure basics",
        content_type="Carousel",
        audience="Patients (general)",
        tone="Educational",
        language="English",
    )

    # The carousel comes back as a draft (slides + rendered panoramas), not as content.
    assert set(content_by_key.keys()) == {AssetKey.IMAGES, AssetKey.REEL, AssetKey.SCRIPT, AssetKey.CAPTION, AssetKey.POST}
    assert len(carousel.slides) == 4 and len(carousel.backgrounds) == 1

    assert len(content_by_key[AssetKey.IMAGES]["urls"]) == 4
    post = content_by_key[AssetKey.POST]
    assert len(post["urls"]) == 1 and post["heading"] and post["body"]

    # the one combined URL batch was sliced correctly rather than reusing images
    all_urls = content_by_key[AssetKey.IMAGES]["urls"] + post["urls"]
    assert len(all_urls) == len(set(all_urls)) == 5

    # The reel is the short script; the video script is its own, longer one.
    assert len(content_by_key[AssetKey.REEL]["beats"]) == 5 and len(content_by_key[AssetKey.SCRIPT]["beats"]) == 7
    assert content_by_key[AssetKey.CAPTION]["caption"]
