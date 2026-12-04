from collections.abc import Collection, Sequence
from typing import Any

from app.models.enums import AssetKey
from app.services.carousel_templates import CarouselTemplate, parse_template_slides
from app.services.providers.content_generation.base import ALL_ASSETS, ContentGenerationProvider
from app.services.providers.common import (
    PANORAMA_ASPECT,
    CarouselContent,
    CarouselSlide,
    ContentIdea,
    ContentPackage,
    ImageSpec,
    NewsArticle,
    ReferenceImage,
    DEFAULT_VIDEO_SECONDS,
    REEL_SECONDS,
    ScriptLength,
    video_beat_labels,
    TemplateCarousel,
    WeeklyPlanAssignment,
    carousel_background_groups,
)

_SAMPLE_TOPICS = [
    ("Which heart tests you actually need", "Preventive screening"),
    ("Cholesterol report, explained line by line", "Preventive screening"),
    ("Reading your lipid profile", "Preventive screening"),
    ("Screening after forty: a short checklist", "Preventive screening"),
    ("Family history is not a verdict", "Preventive screening"),
    ("Feeling fine is not the same as normal blood pressure", "Hypertension"),
    ("Three habits that move a blood pressure reading", "Hypertension"),
]


def _tag(language: str) -> str:
    """Canned copy in another language is tagged with it, so it's recognisable in tests."""
    return "" if language == "English" else f"[{language}] "


class MockContentGenerationProvider(ContentGenerationProvider):
    async def generate_ideas(self, specialization: str, count: int, language: str = "English") -> list[dict[str, str]]:
        return [
            {"topic": topic, "label": genre}
            for topic, genre in (_SAMPLE_TOPICS * ((count // len(_SAMPLE_TOPICS)) + 1))[:count]
        ]

    async def generate_topic_series(
        self, title: str, description: str, specialization: str, count: int = 7, language: str = "English"
    ) -> list[dict[str, str]]:
        angles = ["The news", "Who is at risk", "What causes it", "Myths", "Prevention", "When to see a doctor", "Takeaway"]
        return [
            {"topic": title if i == 0 else f"{title}: {angles[i % len(angles)].lower()}", "label": angles[i % len(angles)]}
            for i in range(count)
        ]

    async def generate_strategy(
        self, topic: str, content_type: str, audience: str, tone: str, background: str = "", language: str = "English",
    ) -> str:
        return (
            f"A {tone.lower()} {content_type.lower()} explaining '{topic}' for {audience}, "
            "leading with a relatable hook, one clear takeaway, and a citation footer."
        )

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
        # A refined round gets new titles, so it's visibly a different set.
        round_ = "Refined: " if details.strip() or previous else ""
        focus = f" Focus: {details.strip()}" if details.strip() else ""
        angles = ["The everyday moment", "A common belief", "Inside the body", "What to do", "Clinic questions"]
        return [
            ContentIdea(
                title=f"{round_}{angles[i % len(angles)]} ({i + 1})",
                hook=f"You've probably wondered about {topic.lower()}.",
                plan=f"A {tone.lower()} {content_type.lower()} for {audience} on {topic}, angle {i + 1}.{focus}",
            )
            for i in range(count)
        ]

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
        return ContentIdea(
            title=f"Refined: {idea.title}"[:200], hook=idea.hook, plan=f"{idea.plan} Focus: {details.strip()}"[:1200],
        )

    async def generate_caption(
        self, topic: str, language: str, background: str = "", audience: str = "Patients (general)",
        tone: str = "Educational", keywords: Sequence[str] = (),
    ) -> dict[str, Any]:
        near = f" See a {', '.join(keywords)} near you." if keywords else ""
        return {
            "caption": f"{topic}. Here's what patients should know.{near} ({language})",
            "hashtags": ["#PatientEducation", "#HealthAwareness", "#AskYourDoctor"],
        }

    async def expand_script(
        self, topic: str, beats: list[dict[str, Any]], tone: str, language: str = "English", background: str = "",
        audience: str = "Patients (general)", max_words: int = 200,
    ) -> list[dict[str, Any]]:
        out = [dict(b) for b in beats]
        if out:
            middle = out[len(out) // 2]
            middle["text"] = f"{middle['text']} Here is a little more on {topic}, and why it matters day to day."
        return out

    async def generate_video_script(
        self, topic: str, tone: str, language: str = "English", background: str = "", length: ScriptLength = "reel",
        audience: str = "Patients (general)", seconds: int = DEFAULT_VIDEO_SECONDS,
    ) -> dict[str, Any]:
        if length == "video" and seconds != DEFAULT_VIDEO_SECONDS:
            labels = video_beat_labels(seconds)
            step = seconds / len(labels)
            return {"beats": [
                {"t": f"{round(i * step)}-{seconds if i == len(labels) - 1 else round((i + 1) * step)}s", "label": label,
                 "text": f"{label} for {topic}."}
                for i, label in enumerate(labels)
            ]}
        if length == "video":
            return {
                "beats": [
                    {"t": "0-6s", "label": "Hook", "text": f"Here's something about {topic} most patients miss."},
                    {"t": "6-18s", "label": "Problem", "text": "It builds up quietly, long before any symptom shows."},
                    {"t": "18-32s", "label": "Why it happens", "text": "Small daily habits add up over the years."},
                    {"t": "32-55s", "label": "What to do", "text": "Three simple habits change the outcome, starting this week."},
                    {"t": "55-68s", "label": "Proof", "text": "Regular checks tell you more than how you feel."},
                    {"t": "68-80s", "label": "Recap", "text": "Notice early, act small, and keep checking."},
                    {"t": "80-90s", "label": "CTA", "text": "Save this and check in with your doctor this week."},
                ]
            }
        return {
            "beats": [
                {"t": "0-6s", "label": "Hook", "text": f"Here's something about {topic} most patients miss."},
                {"t": "6-20s", "label": "Problem", "text": "It builds up quietly, before any symptom shows."},
                {"t": "20-40s", "label": "Payoff", "text": "Three simple habits change the outcome."},
                {"t": "40-54s", "label": "Proof", "text": "Regular checks tell you more than how you feel."},
                {"t": f"54-{REEL_SECONDS}s", "label": "CTA", "text": "Save this and check in with your doctor this week."},
            ]
        }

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
        canned = [
            (topic, "An educational overview for patients."),
            ("Why it matters", "Early awareness changes outcomes."),
            ("What to do", "Talk to your doctor about a simple next step."),
            ("Sources", "Reviewed clinical guidance."),
        ]
        canned += [(f"Point {i + 1}", "One more thing worth knowing.") for i in range(len(canned), slide_count)]
        tag = _tag(language)
        slides = [CarouselSlide(heading=f"{tag}{heading}", body=f"{tag}{body}") for heading, body in canned[:slide_count]]

        return CarouselContent(slides=slides, image_specs=self._panoramas(topic, tone, slides))

    @staticmethod
    def _panoramas(topic: str, tone: str, slides: Sequence[CarouselSlide]) -> list[ImageSpec]:
        # One panorama per background group, spread across its slides.
        return [
            ImageSpec(
                subject=f"{topic} - everyday scene across slides {start + 1}-{start + n}",
                medical_context=topic,
                visual_concept=" then ".join(s.heading for s in slides[start:start + n]),
                style=f"photorealistic editorial photograph, {tone.lower()} tone, soft natural light",
                composition="calm darker band through the middle of each slide for the text",
                aspect_ratio=PANORAMA_ASPECT[n],
                panels=n,
                seed=7,
            )
            for start, n in carousel_background_groups(len(slides))
        ]

    async def generate_carousel_background_specs(
        self,
        topic: str,
        slides: Sequence[CarouselSlide],
        audience: str,
        tone: str,
        reference_images: Sequence[ReferenceImage] = (),
    ) -> list[ImageSpec]:
        return self._panoramas(topic, tone, slides)

    async def generate_image_specs(
        self,
        topic: str,
        content_type: str,
        audience: str,
        tone: str,
        count: int,
        reference_images: Sequence[ReferenceImage] = (),
    ) -> list[ImageSpec]:
        return [
            ImageSpec(
                subject=f"{topic} - image {i + 1}",
                medical_context=topic,
                visual_concept="Standalone visual for the topic, following the doctor's reference images",
                style=f"clean flat illustration, {tone.lower()} tone, clinical-friendly, brand navy/teal palette",
                composition="centered subject, generous negative space",
            )
            for i in range(count)
        ]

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
        return {
            "heading": topic[:60],
            "body": "One small step this week: ask your doctor what it means for you.",
            "image_spec": ImageSpec(
                subject=topic, medical_context=topic, visual_concept="An everyday moment the topic is about",
                style=f"photorealistic editorial photograph, {tone.lower()} tone", composition="calm darker lower half",
            ),
        }

    async def generate_weekly_plan(
        self, articles: list[NewsArticle], specialization: str, day_count: int = 7, language: str = "English"
    ) -> list[WeeklyPlanAssignment]:
        chosen = (articles * ((day_count // max(len(articles), 1)) + 1))[:day_count]
        return [
            WeeklyPlanAssignment(day_index=i, source_index=i % len(articles), label=article.title[:60])
            for i, article in enumerate(chosen)
        ]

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
        raw: dict[str, Any] = {}
        tag = _tag(language)
        for i, layout in enumerate(template.slides):
            fields: dict[str, Any] = {t.name: f"{tag}{topic} {t.name} {i + 1}"[: t.max_chars] for t in layout.fields}
            for lst in layout.lists:
                fields[lst.name] = [f"{tag}{lst.name.title()} {k + 1}" for k in range(lst.count)]
            if layout.items:
                fields["items"] = [
                    {**{t.name: f"{tag}{t.name.title()} {k + 1}"[: t.max_chars] for t in layout.items.fields},
                     **({"points": [f"Point {j + 1}" for j in range(layout.items.points)]} if layout.items.points else {})}
                    for k in range(layout.items.count)
                ]
            raw[f"slide_{i + 1}"] = fields
        specs = [
            ImageSpec(subject=f"{topic} - slide {i + 1} picture", medical_context=topic,
                      visual_concept=template.slides[i].image_hint, style=template.image_style,
                      composition="one clear subject filling the box", aspect_ratio=aspect)
            for i, aspect in template.image_slots
        ]
        return TemplateCarousel(slides=parse_template_slides(template, raw), image_specs=specs)

    async def generate_template_image_spec(
        self,
        topic: str,
        template: CarouselTemplate,
        slide_index: int,
        fields: dict[str, Any],
        audience: str,
        reference_images: Sequence[ReferenceImage] = (),
    ) -> ImageSpec:
        layout = template.slides[slide_index]
        return ImageSpec(
            subject=f"{fields.get('title') or topic} - new picture", medical_context=topic,
            visual_concept=layout.image_hint, style=template.image_style,
            composition="one clear subject filling the box", aspect_ratio=layout.image or "1:1",
        )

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
        # Reference images can't change canned output - accepted so the mock honours the
        # same contract as a real, vision-capable provider.
        carousel = await self.generate_carousel_content(topic, content_type, audience, tone, slide_count, language=language)
        caption = await self.generate_caption(topic, language)
        reel = await self.generate_video_script(topic, tone)
        script = await self.generate_video_script(topic, tone, length="video", seconds=video_seconds)
        strategy = await self.generate_strategy(topic, content_type, audience, tone)

        generic_image_specs = [
            ImageSpec(
                subject=f"{topic} - supporting image {i + 1}",
                medical_context=topic,
                visual_concept="Supporting visual for the broader content package",
                style=f"clean flat illustration, {tone.lower()} tone, clinical-friendly, brand navy/teal palette",
                composition="centered subject, generous negative space",
            )
            for i in range(4)
        ]
        post = await self.generate_post_content(topic, content_type, audience, tone, language)

        parts = set(parts)
        caption_on = AssetKey.CAPTION in parts
        templated = (
            await self.generate_template_carousel(topic, carousel_template, audience, tone, language)
            if carousel_template and AssetKey.CAROUSEL in parts else TemplateCarousel()
        )
        return ContentPackage(
            strategy_text=strategy,
            caption=caption["caption"] if caption_on else "",
            hashtags=caption["hashtags"] if caption_on else [],
            reel_script=reel if AssetKey.REEL in parts else {},
            video_script=script if AssetKey.SCRIPT in parts else {},
            carousel_slides=carousel.slides if AssetKey.CAROUSEL in parts and not carousel_template else [],
            carousel_image_specs=(
                templated.image_specs if carousel_template else carousel.image_specs if AssetKey.CAROUSEL in parts else []
            ) if pictures else [],
            carousel_template_slides=templated.slides if carousel_template and AssetKey.CAROUSEL in parts else [],
            generic_image_specs=generic_image_specs if AssetKey.IMAGES in parts else [],
            post_image_spec=post["image_spec"] if AssetKey.POST in parts else None,
            post_heading=post["heading"] if AssetKey.POST in parts else "",
            post_body=post["body"] if AssetKey.POST in parts else "",
        )
