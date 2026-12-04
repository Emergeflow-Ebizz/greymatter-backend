from abc import ABC, abstractmethod
from collections.abc import Collection, Sequence
from typing import Any

from app.models.enums import AssetKey
from app.services.carousel_templates import CarouselTemplate
from app.services.providers.common import (
    CarouselContent,
    CarouselSlide,
    ContentIdea,
    ContentPackage,
    ImageSpec,
    NewsArticle,
    ReferenceImage,
    DEFAULT_VIDEO_SECONDS,
    ScriptLength,
    TemplateCarousel,
    WeeklyPlanAssignment,
)

ALL_ASSETS: frozenset[AssetKey] = frozenset(AssetKey)


class ContentGenerationProvider(ABC):
    """Text-generation backend: idea suggestions, strategy, captions, video scripts.
    Implement one adapter per real provider (e.g. OpenAIContentProvider) and select it
    via the CONTENT_PROVIDER env var — call sites never change."""

    @abstractmethod
    async def generate_ideas(self, specialization: str, count: int, language: str = "English") -> list[dict[str, str]]:
        """Return `count` {topic, label} suggestions for a doctor's specialization, written in `language`."""

    @abstractmethod
    async def generate_topic_series(
        self, title: str, description: str, specialization: str, count: int = 7, language: str = "English"
    ) -> list[dict[str, str]]:
        """A week of daily topics on one trending story: `count` {topic, label}, each a
        different angle, in an order that builds (day 1 explains the news itself). Grounded
        in the story given; nothing invented."""

    @abstractmethod
    async def generate_strategy(
        self, topic: str, content_type: str, audience: str, tone: str, background: str = "", language: str = "English",
    ) -> str:
        """Return a short strategy/angle paragraph for the given topic and content type,
        written in `language` (the content's language, so the hook is the exact opening line).

        `background` (here and below) is generation_background's text: the plan the doctor
        approved and/or the news article a weekly-plan topic came from, or empty."""

    @abstractmethod
    async def generate_content_ideas(
        self,
        topic: str,
        content_type: str,
        audience: str,
        tone: str,
        language: str = "English",
        count: int = 5,
        details: str = "",
        previous: Sequence[str] = (),
        background: str = "",
    ) -> list[ContentIdea]:
        """Return `count` different ideas (title, hook, plan) for the create page, written in
        `language` (the content's language, so the hook is its real opening line). `details`
        is the doctor's own description of what they want (from Refine); `previous` the
        titles of ideas already shown, not to repeat."""

    @abstractmethod
    async def refine_content_idea(
        self,
        topic: str,
        content_type: str,
        audience: str,
        tone: str,
        idea: ContentIdea,
        details: str,
        language: str = "English",
        background: str = "",
    ) -> ContentIdea:
        """One idea rewritten to follow the doctor's own description (Refine on that idea),
        keeping what still fits; the other ideas on the page are untouched."""

    @abstractmethod
    async def generate_caption(
        self, topic: str, language: str, background: str = "", audience: str = "Patients (general)",
        tone: str = "Educational", keywords: Sequence[str] = (),
    ) -> dict[str, Any]:
        """Return {caption, hashtags} for the topic in the target language, written for the
        audience in the tone the doctor chose. `keywords` are the doctor's search phrases
        ("Cardiologist in Pune"): worked into the wording naturally, exactly as given in
        English, whatever the caption's language."""

    @abstractmethod
    async def generate_video_script(
        self, topic: str, tone: str, language: str = "English", background: str = "", length: ScriptLength = "reel",
        audience: str = "Patients (general)", seconds: int = DEFAULT_VIDEO_SECONDS,
    ) -> dict[str, Any]:
        """Return a beat-by-beat script: {beats: [{t, label, text}]}, spoken text in `language`.
        `length` "reel" is the short script (REEL_SECONDS at most, beats fitted to it); "video" is the longer one, running
        `seconds` (the length the doctor chose)."""

    @abstractmethod
    async def expand_script(
        self, topic: str, beats: list[dict[str, Any]], tone: str, language: str = "English", background: str = "",
        audience: str = "Patients (general)", max_words: int = 200,
    ) -> list[dict[str, Any]]:
        """"Expand on this idea": the same beats, every line kept, with a few sentences added
        that go deeper, the whole at most `max_words` spoken words. Same count and labels as
        given; the caller sets the time ranges."""

    @abstractmethod
    async def generate_carousel_content(
        self,
        topic: str,
        content_type: str,
        audience: str,
        tone: str,
        slide_count: int = 4,
        reference_images: Sequence[ReferenceImage] = (),
        language: str = "English",
        background: str = "",
    ) -> CarouselContent:
        """One call that returns both the slide copy and the carousel's background panorama
        specs (one per carousel_background_groups() group, each spread across several slides),
        so the caller never goes back to the text model per slide. `reference_images` steer
        the image specs, as in generate_content_package."""

    @abstractmethod
    async def generate_carousel_background_specs(
        self,
        topic: str,
        slides: Sequence[CarouselSlide],
        audience: str,
        tone: str,
        reference_images: Sequence[ReferenceImage] = (),
    ) -> list[ImageSpec]:
        """New background panorama specs for an existing carousel whose text stays as it is
        (one per carousel_background_groups(len(slides)) group), for "Regenerate background"."""

    @abstractmethod
    async def generate_template_carousel(
        self,
        topic: str,
        template: CarouselTemplate,
        audience: str,
        tone: str,
        language: str = "English",
        reference_images: Sequence[ReferenceImage] = (),
        background: str = "",
    ) -> TemplateCarousel:
        """A carousel in a designed template: every layout field of its slides, plus one
        picture spec per picture box at the box's aspect ratio (regenerating the carousel)."""

    @abstractmethod
    async def generate_template_image_spec(
        self,
        topic: str,
        template: CarouselTemplate,
        slide_index: int,
        fields: dict[str, Any],
        audience: str,
        reference_images: Sequence[ReferenceImage] = (),
    ) -> ImageSpec:
        """A new picture for one template slide's picture box, fitting its words and its
        box's aspect ratio (the studio's "Regenerate image")."""

    @abstractmethod
    async def generate_image_specs(
        self,
        topic: str,
        content_type: str,
        audience: str,
        tone: str,
        count: int,
        reference_images: Sequence[ReferenceImage] = (),
    ) -> list[ImageSpec]:
        """One call returning `count` standalone image specs for the topic, guided by the
        reference images. Used when regenerating the Images / Post asset of a project that
        has reference images - without them those assets go straight to the image model."""

    @abstractmethod
    async def generate_post_content(
        self,
        topic: str,
        content_type: str,
        audience: str,
        tone: str,
        language: str = "English",
        reference_images: Sequence[ReferenceImage] = (),
        background: str = "",
    ) -> dict[str, Any]:
        """One call for the single-image post: {heading, body, image_spec} - the words drawn
        over the post and the `ImageSpec` for its 4:5 background."""

    @abstractmethod
    async def generate_weekly_plan(
        self, articles: list[NewsArticle], specialization: str, day_count: int = 7, language: str = "English"
    ) -> list[WeeklyPlanAssignment]:
        """Pick and order `day_count` of the given real articles into a weekly content
        calendar in a single call. The model selects and labels - it never invents a
        topic; each returned `source_index` must point back into `articles`."""

    @abstractmethod
    async def generate_content_package(
        self,
        topic: str,
        content_type: str,
        audience: str,
        tone: str,
        language: str,
        slide_count: int = 4,
        reference_images: Sequence[ReferenceImage] = (),
        background: str = "",
        parts: Collection[AssetKey] = ALL_ASSETS,
        carousel_template: CarouselTemplate | None = None,
        video_seconds: int = DEFAULT_VIDEO_SECONDS,
        pictures: bool = True,
    ) -> ContentPackage:
        """With `carousel_template`, the carousel is that template's slides and picture
        specs (carousel_template_slides, carousel_image_specs) instead of plain slides.

        One call that returns everything a project's assets need - caption, video
        script, carousel copy, and every image spec the project requires - so asset
        generation never makes more than this one text-model call per project.

        `parts` are the project's assets (see ASSETS_BY_CONTENT_TYPE): only their content
        and image specs are generated; the other ContentPackage fields stay empty.

        `reference_images` are the doctor's uploads from Create; a provider that can see
        images should let them guide the visual direction of the image specs.

        `pictures=False` asks for the words only: no carousel background or template picture
        specs (a Content Studio language version keeps the base carousel's pictures)."""
