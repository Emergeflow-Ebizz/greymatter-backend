"""The designed carousel templates: a fixed set of slide layouts each (a cover, the middle
layouts, a closing layout), with the fields every layout shows. A carousel of more slides
than the template has repeats its middle layouts in turn; one of fewer drops the later
middle layouts. Either way it opens on the cover and ends on the closing layout. The web app draws them (src/lib/carouselTemplates.js and
src/components/templates/), the content model fills exactly these fields, and pictures
inside a slide are generated at their box's shape, in the template's illustration style.

A template slide is stored like any carousel slide - `heading` and `body` (so the mobile
app and exports still have the words) - plus `template`: the layout's fields. See
app/schemas/studio.py TemplateFields for the stored shape."""

from dataclasses import dataclass, field, replace
from typing import Any

from app.models.enums import PlanTier


def layout_order(layouts: int, slide_count: int | None) -> list[int]:
    """Which layout each of `slide_count` slides uses: the cover first, the closing layout
    last, and the middle layouts in turn between them. None = every layout once."""
    if slide_count is None or slide_count == layouts:
        return list(range(layouts))
    if slide_count <= 1 or layouts <= 1:
        return [0] * max(slide_count, 1)
    middle = list(range(1, layouts - 1)) or [0]
    return [0] + [middle[i % len(middle)] for i in range(slide_count - 2)] + [layouts - 1]


@dataclass(frozen=True)
class Text:
    name: str
    """kicker | title | body | items_label | quote | cta | note (or, in an item: label |
    title | text | value | unit)."""
    max_chars: int
    hint: str


@dataclass(frozen=True)
class Items:
    count: int
    fields: tuple[Text, ...]
    hint: str
    points: int = 0
    """Short bullet points per item (the side-by-side comparison), each under 26 characters."""


@dataclass(frozen=True)
class TextList:
    name: str
    """flow (labels of a simple left-to-right diagram) | columns (table headings)."""
    count: int
    max_chars: int
    hint: str


@dataclass(frozen=True)
class SlideLayout:
    purpose: str
    fields: tuple[Text, ...]
    items: Items | None = None
    lists: tuple[TextList, ...] = ()
    image: str | None = None
    """The picture box's aspect ratio (e.g. "1:1"), or None for a slide without one."""
    image_hint: str = ""


@dataclass(frozen=True)
class CarouselTemplate:
    key: str
    name: str
    description: str
    tier: PlanTier
    image_style: str
    """How every picture in this template looks, so it sits in the design (style, palette,
    and the plain background colour of its box)."""
    slides: tuple[SlideLayout, ...] = field(default_factory=tuple)
    order: tuple[int, ...] = ()
    """Each slide's layout number among the template's own layouts (see `sized`). Empty =
    the template's own slides, in order."""
    design: tuple[tuple[dict, ...], ...] = ()
    """An uploaded design's placeholders (app/services/design_placeholders.py), per page:
    its content and brand boxes, a brand box with its `text` filled in. Its slides are
    stored with a `design` (the page and its boxes with their words), not `template` fields."""
    design_aspect: float = 1.25
    """An uploaded design's page height over its width (1.25 = 4:5)."""

    @property
    def image_slots(self) -> list[tuple[int, str]]:
        """(slide index, aspect ratio) of every picture box, in slide order."""
        return [(i, s.image) for i, s in enumerate(self.slides) if s.image]

    def layout_of(self, slide_index: int) -> int:
        return self.order[slide_index] if self.order else slide_index

    def sized(self, slide_count: int | None) -> "CarouselTemplate":
        """The template laid out over `slide_count` slides (layout_order)."""
        order = layout_order(len(self.slides), slide_count)
        return replace(self, slides=tuple(self.slides[i] for i in order), order=tuple(order))


_TITLE_HOOK = "the hook, as the title"

TEMPLATES: dict[str, CarouselTemplate] = {
    t.key: t
    for t in (
        CarouselTemplate(
            key="vitals",
            name="Vital Signs",
            description="Dark monitor look with a running ECG line: readings, steps, range cards and a fill-in health card.",
            tier=PlanTier.FREE,
            image_style=(
                "glowing neon line-art medical illustration, thin teal-green and cyan strokes, flat 2D, minimal, "
                "centred, on a plain very dark navy (#101C2E) background"
            ),
            slides=(
                SlideLayout(
                    purpose="Cover: what the reader will learn, with three example readings.",
                    fields=(
                        Text("kicker", 30, "a short label above the title, e.g. 'YOUR BODY, YOUR NUMBERS'"),
                        Text("title", 46, _TITLE_HOOK),
                        Text("body", 100, "one or two sentences on what the carousel covers"),
                        Text("items_label", 20, "label above the readings, e.g. 'EXAMPLE READINGS'"),
                    ),
                    items=Items(3, (
                        Text("label", 6, "a short code, e.g. 'HR'"),
                        Text("value", 8, "e.g. '72'"),
                        Text("unit", 6, "e.g. 'bpm', or empty"),
                    ), "three example readings for the topic, typical healthy values as patient leaflets show them"),
                    image="1:1",
                    image_hint="the organ or object the topic is about",
                ),
                SlideLayout(
                    purpose="How to: four short steps the reader can do.",
                    fields=(
                        Text("kicker", 20, "e.g. 'TRY IT NOW'"),
                        Text("title", 44, "what the steps achieve"),
                        Text("body", 90, "one sentence of context"),
                        Text("note", 60, "one short fact for the slide's footer"),
                    ),
                    items=Items(4, (Text("text", 80, "one step"),), "four short practical steps or points, in order"),
                    image="3:4",
                    image_hint="the action or habit the steps describe",
                ),
                SlideLayout(
                    purpose="Ranges: four measures with typical values the reader compares with their own.",
                    fields=(
                        Text("kicker", 20, "e.g. 'YOUR NORMAL'"),
                        Text("title", 40, "e.g. 'Your ranges at a glance'"),
                        Text("body", 90, "one sentence, e.g. what the values are for"),
                        Text("note", 70, "a short footer line, e.g. 'Typical adult values. Your doctor sets your own.'"),
                    ),
                    items=Items(4, (
                        Text("label", 20, "the measure, e.g. 'RESTING PULSE'"),
                        Text("value", 9, "the typical range, e.g. '60-100'"),
                        Text("unit", 6, "e.g. 'bpm', or empty"),
                    ), "four measures related to the topic with typical, widely accepted reference ranges"),
                ),
                SlideLayout(
                    purpose="Takeaway: a card the reader saves and fills in.",
                    fields=(
                        Text("kicker", 20, "e.g. 'SAVE THIS CARD'"),
                        Text("title", 34, "e.g. 'Your personal health card'"),
                        Text("items_label", 22, "the card's header, e.g. 'MY HEALTH CARD'"),
                        Text("quote", 90, "the single takeaway, one line"),
                        Text("note", 90, "what to do with the card, e.g. 'Screenshot it and fill it in after your next check-up.'"),
                    ),
                    items=Items(4, (Text("label", 22, "a fill-in field, e.g. 'MY BLOOD PRESSURE'"),),
                                "four things the reader writes down on the card"),
                ),
            ),
        ),
        CarouselTemplate(
            key="warm",
            name="Warm Explainer",
            description="Soft peach and plum with a heartbeat line: a friendly cover, causes, signs and a key takeaway.",
            tier=PlanTier.FREE,
            image_style=(
                "flat vector illustration with soft rounded shapes in coral (#F0533E), salmon and deep plum, friendly, "
                "centred, on a plain soft peach-white (#FFF6F1) background"
            ),
            slides=(
                SlideLayout(
                    purpose="Cover: the hook and what the reader will learn.",
                    fields=(
                        Text("title", 44, _TITLE_HOOK),
                        Text("body", 110, "two short sentences: why it matters and what follows"),
                        Text("cta", 18, "e.g. 'Swipe to learn'"),
                    ),
                    image="1:1",
                    image_hint="the topic shown simply, e.g. red blood cells for anaemia",
                ),
                SlideLayout(
                    purpose="What it is: a plain explanation, a three-step diagram, and three common causes.",
                    fields=(
                        Text("title", 32, "e.g. 'What is anaemia?'"),
                        Text("body", 120, "a plain one- or two-sentence explanation"),
                        Text("items_label", 20, "e.g. 'COMMON CAUSES'"),
                    ),
                    lists=(TextList("flow", 3, 16, "three stages of how it works, e.g. 'Lungs', 'Red blood cells', 'Your body'"),),
                    items=Items(3, (
                        Text("title", 16, "e.g. 'Low iron'"),
                        Text("text", 48, "one short line"),
                    ), "three common causes or types"),
                ),
                SlideLayout(
                    purpose="Signs to notice: six short symptoms and one practical tip.",
                    fields=(
                        Text("title", 26, "e.g. 'Signs to notice'"),
                        Text("body", 80, "one sentence"),
                        Text("note", 100, "a practical tip, shown in a highlighted banner"),
                    ),
                    items=Items(6, (Text("text", 26, "a sign or symptom"),), "six signs or symptoms"),
                ),
                SlideLayout(
                    purpose="Key takeaway: the one message, three points and a share line.",
                    fields=(
                        Text("title", 24, "e.g. 'Key takeaway'"),
                        Text("quote", 110, "the single takeaway, in one or two sentences"),
                        Text("cta", 60, "a share line, e.g. 'Share this with someone who is always tired.'"),
                        Text("note", 90, "a short general-awareness line"),
                    ),
                    items=Items(3, (Text("text", 50, "a point"),), "three points to remember"),
                ),
            ),
        ),
        CarouselTemplate(
            key="guide",
            name="Health Guide",
            description="Calm sage and serif type with a flowing line: a guide cover, a comparison table, four ways to act.",
            tier=PlanTier.PRO,
            image_style=(
                "minimal line illustration, thin sage-green (#5E7F63) strokes with pale sage fills, calm, lots of empty "
                "space, on a plain white background"
            ),
            slides=(
                SlideLayout(
                    purpose="Cover: a guide to the topic.",
                    fields=(
                        Text("kicker", 20, "a topic tag, e.g. 'Seasonal health'"),
                        Text("title", 46, _TITLE_HOOK),
                        Text("body", 110, "one sentence on what the guide covers"),
                    ),
                    image="16:9",
                    image_hint="two or three simple objects that stand for the topic, side by side",
                ),
                SlideLayout(
                    purpose="Comparison table: five rows comparing two things.",
                    fields=(
                        Text("title", 30, "e.g. 'Flu or common cold?'"),
                        Text("body", 90, "one sentence"),
                    ),
                    lists=(TextList("columns", 3, 12, "the table headings: the row-label column, then the two things compared, e.g. 'SYMPTOM', 'FLU', 'COLD'"),),
                    items=Items(5, (
                        Text("title", 16, "the row label, e.g. 'Fever'"),
                        Text("value", 22, "the first thing's answer"),
                        Text("text", 22, "the second thing's answer"),
                    ), "five rows comparing the two things (or 'before' and 'after', 'normal' and 'see a doctor')"),
                ),
                SlideLayout(
                    purpose="Four ways to act: numbered actions with a line each.",
                    fields=(Text("title", 34, "e.g. 'Four ways to protect yourself'"),),
                    items=Items(4, (
                        Text("title", 32, "the action"),
                        Text("text", 56, "one line on how or why"),
                    ), "four practical actions"),
                ),
                SlideLayout(
                    purpose="Key takeaway, and when to see a doctor.",
                    fields=(
                        Text("title", 24, "e.g. 'Key takeaway'"),
                        Text("quote", 90, "the single takeaway"),
                        Text("items_label", 40, "e.g. 'SEE A DOCTOR PROMPTLY IF YOU HAVE'"),
                        Text("note", 80, "a share line"),
                    ),
                    items=Items(3, (Text("text", 52, "a warning sign"),), "three warning signs that need a doctor"),
                ),
            ),
        ),
        CarouselTemplate(
            key="pastel",
            name="Pastel Panels",
            description="A different pastel for every slide with a dotted line running through: icon cards and a side-by-side.",
            tier=PlanTier.PRO,
            image_style=(
                "flat vector illustration in violet (#6A4BE0) and lavender with a touch of orange, rounded friendly "
                "shapes, centred, on a plain white background"
            ),
            slides=(
                SlideLayout(
                    purpose="Cover: the hook and what the reader will learn.",
                    fields=(
                        Text("kicker", 22, "a topic label, e.g. 'THYROID HEALTH'"),
                        Text("title", 40, _TITLE_HOOK),
                        Text("body", 90, "one sentence on what follows"),
                    ),
                    image="1:1",
                    image_hint="the organ or object the topic is about",
                ),
                SlideLayout(
                    purpose="What it does: three icon cards and one fact next to a small picture.",
                    fields=(
                        Text("title", 30, "e.g. 'What does the thyroid do?'"),
                        Text("body", 100, "one plain sentence"),
                        Text("note", 100, "one memorable fact, shown next to a small picture"),
                    ),
                    items=Items(3, (
                        Text("title", 18, "e.g. 'Energy use'"),
                        Text("text", 40, "one short line"),
                    ), "three things it does or affects"),
                    image="1:1",
                    image_hint="a small, simple picture for the fact",
                ),
                SlideLayout(
                    purpose="Side by side: two cases with four points each.",
                    fields=(
                        Text("title", 28, "e.g. 'Too little or too much?'"),
                        Text("body", 70, "one sentence"),
                        Text("note", 110, "one line on why a doctor's check matters"),
                    ),
                    items=Items(2, (
                        Text("label", 22, "a small label, e.g. 'TOO LITTLE HORMONE'"),
                        Text("title", 16, "e.g. 'Underactive'"),
                    ), "the two cases compared", points=4),
                ),
                SlideLayout(
                    purpose="Key takeaway: the one message and three short points.",
                    fields=(
                        Text("title", 24, "e.g. 'Key takeaway'"),
                        Text("quote", 80, "the single takeaway"),
                        Text("cta", 60, "a question that nudges a check-up"),
                        Text("note", 90, "a short general-awareness line"),
                    ),
                    items=Items(3, (Text("text", 26, "a short point"),), "three short points, shown as check chips"),
                ),
            ),
        ),
        CarouselTemplate(
            key="snapshot",
            name="Lab Snapshot",
            description="Deep navy grid and lime with a progress bar: a three-step timeline, a colour-coded range scale.",
            tier=PlanTier.PREMIUM,
            image_style=(
                "flat illustration with coral-red and lime (#C8F031) accents, simple shapes, centred, on a plain deep navy "
                "(#232B66) background"
            ),
            slides=(
                SlideLayout(
                    purpose="Cover: the test or number and what it tells you.",
                    fields=(
                        Text("kicker", 24, "e.g. 'BLOOD SUGAR BASICS'"),
                        Text("title", 40, _TITLE_HOOK),
                        Text("body", 80, "one sentence"),
                        Text("cta", 14, "e.g. 'SWIPE'"),
                    ),
                    image="1:1",
                    image_hint="the cell, organ or object the test is about",
                ),
                SlideLayout(
                    purpose="How it works: a three-step timeline and three facts.",
                    fields=(
                        Text("title", 30, "e.g. 'A three-month snapshot'"),
                        Text("body", 100, "one plain sentence"),
                    ),
                    lists=(TextList("flow", 3, 12, "three short timeline labels, e.g. 'Month 1', 'Month 2', 'Month 3'"),),
                    items=Items(3, (
                        Text("title", 22, "e.g. '2 to 3 months'"),
                        Text("text", 40, "one short line"),
                    ), "three key facts"),
                ),
                SlideLayout(
                    purpose="Ranges: three bands on a colour-coded scale.",
                    fields=(
                        Text("title", 30, "e.g. 'HbA1c ranges in adults'"),
                        Text("body", 60, "one sentence"),
                        Text("note", 90, "one line for people already diagnosed"),
                    ),
                    items=Items(3, (
                        Text("title", 18, "the band, e.g. 'Below 5.7%'"),
                        Text("text", 14, "what it means, e.g. 'Normal'"),
                        Text("value", 8, "the boundary shown on the scale after this band, e.g. '5.7%' (empty for the last)"),
                    ), "three bands from low to high, with widely accepted cut-offs"),
                ),
                SlideLayout(
                    purpose="Key takeaway: the one message and three checks.",
                    fields=(
                        Text("title", 24, "e.g. 'Key takeaway'"),
                        Text("quote", 80, "the single takeaway"),
                        Text("cta", 70, "a question for their doctor"),
                        Text("note", 70, "a short general-awareness line"),
                    ),
                    items=Items(3, (Text("text", 40, "a point"),), "three points to remember"),
                ),
            ),
        ),
        CarouselTemplate(
            key="circles",
            name="Calm Circles",
            description="Soft grey with big blue and teal circles flowing across the slides and tall bold headlines: a cover and three tips.",
            tier=PlanTier.PRO,
            image_style=(
                "soft flat illustration in sky blue (#5CB0D6) and teal (#80DFE5), simple rounded shapes, centred, on a "
                "plain light grey (#F0F1F0) background"
            ),
            slides=(
                SlideLayout(
                    purpose="Cover: the hook in a few bold words, set very large.",
                    fields=(
                        Text("kicker", 26, "a short topic label, e.g. 'STRESS AND YOUR HEALTH'"),
                        Text("title", 28, "the hook in three to five short words, e.g. 'Transform chaos into calm'"),
                    ),
                ),
                SlideLayout(
                    purpose="Tip 1: a short headline and two plain sentences.",
                    fields=(
                        Text("title", 22, "two or three words, e.g. 'Mindful breathing'"),
                        Text("body", 120, "one or two plain sentences that explain the tip"),
                    ),
                ),
                SlideLayout(
                    purpose="Tip 2: a short headline and two plain sentences.",
                    fields=(
                        Text("title", 22, "two or three words, e.g. 'Grounding in the present'"),
                        Text("body", 120, "one or two plain sentences that explain the tip"),
                    ),
                ),
                SlideLayout(
                    purpose="Tip 3: the last tip, or what to take away, as a short headline and two plain sentences.",
                    fields=(
                        Text("title", 22, "two or three words, e.g. 'Mindful awareness'"),
                        Text("body", 120, "one or two plain sentences, ending on when to see a doctor if it fits"),
                    ),
                ),
            ),
        ),
        CarouselTemplate(
                    key="mono",
                    name="Mono Bold",
                    description="Pale grey with huge uppercase headlines that run from light into bold, italic notes and big faded tip numbers: a cover, five tips and a closing line.",
                    tier=PlanTier.FREE,
                    image_style=(
                        "minimal flat black line illustration, simple shapes, centred, on a plain light grey (#F0F0F0) background"
                    ),
                    slides=(
                        SlideLayout(
                            purpose="Cover: the hook as one big headline, light words running into a bold ending.",
                            fields=(
                                Text("kicker", 18, "a short topic hashtag, e.g. '#SLEEPWELL'"),
                                Text("title", 30, "the first words of the hook, shown light, e.g. 'Better sleep starts with'"),
                                Text("quote", 18, "the last one to three words of the hook, shown bold, e.g. 'these habits'"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Tip 1: the first tip as a two-part headline and one plain sentence.",
                            fields=(
                                Text("kicker", 18, "the same short hashtag as the cover, e.g. '#SLEEPWELL'"),
                                Text("title", 14, "the first one or two words of the tip, shown light, e.g. 'Morning'"),
                                Text("quote", 18, "the last one to three words, shown bold, e.g. 'daylight'"),
                                Text("body", 95, "one plain sentence that explains the tip"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Tip 2: the second tip as a two-part headline and one plain sentence.",
                            fields=(
                                Text("kicker", 18, "the same short hashtag as the cover, e.g. '#SLEEPWELL'"),
                                Text("title", 14, "the first one or two words of the tip, shown light, e.g. 'Morning'"),
                                Text("quote", 18, "the last one to three words, shown bold, e.g. 'daylight'"),
                                Text("body", 95, "one plain sentence that explains the tip"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Tip 3: the third tip as a two-part headline and one plain sentence.",
                            fields=(
                                Text("kicker", 18, "the same short hashtag as the cover, e.g. '#SLEEPWELL'"),
                                Text("title", 14, "the first one or two words of the tip, shown light, e.g. 'Morning'"),
                                Text("quote", 18, "the last one to three words, shown bold, e.g. 'daylight'"),
                                Text("body", 95, "one plain sentence that explains the tip"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Tip 4: the fourth tip as a two-part headline and one plain sentence.",
                            fields=(
                                Text("kicker", 18, "the same short hashtag as the cover, e.g. '#SLEEPWELL'"),
                                Text("title", 14, "the first one or two words of the tip, shown light, e.g. 'Morning'"),
                                Text("quote", 18, "the last one to three words, shown bold, e.g. 'daylight'"),
                                Text("body", 95, "one plain sentence that explains the tip"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Tip 5: the last tip as a two-part headline and one plain sentence.",
                            fields=(
                                Text("kicker", 18, "the same short hashtag as the cover, e.g. '#SLEEPWELL'"),
                                Text("title", 14, "the first one or two words of the tip, shown light, e.g. 'Morning'"),
                                Text("quote", 18, "the last one to three words, shown bold, e.g. 'daylight'"),
                                Text("body", 95, "one plain sentence that explains the tip, ending on when to see a doctor if it fits"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Ending: a short closing line for the reader, e.g. a reminder to save or share the post, or the key takeaway.",
                            fields=(
                                Text("kicker", 18, "the same short hashtag as the cover"),
                                Text("title", 26, "the first words of the closing line, shown light, e.g. 'Don't forget to save'"),
                                Text("quote", 18, "the last one to three words, shown bold, e.g. 'this post'"),
                            ),
                        ),
                    ),
                ),
        CarouselTemplate(
            key="serif",
            name="Simple Serif",
            description="Off-white with huge black serif headlines, an italic line under each and a purple hashtag: a cover, five tips and a save-this-post page.",
            tier=PlanTier.FREE,
            image_style=(
                "minimal flat illustration in black and soft purple (#8C52FF), simple shapes, centred, on a plain off-white "
                "(#F9F9F9) background"
            ),
            slides=(
                SlideLayout(
                    purpose="Cover: the hook in two to four short words, set very large.",
                    fields=(
                        Text("kicker", 18, "a short hashtag topic tag in capitals, the same on every slide, e.g. '#SLEEPWELL'"),
                        Text("title", 26, "the hook in two to four short words, e.g. 'Rest is medicine'"),
                    ),
                ),
                SlideLayout(
                    purpose="Tip 1: a two or three word headline and one plain sentence.",
                    fields=(
                        Text("kicker", 18, "a short hashtag topic tag in capitals, the same on every slide, e.g. '#SLEEPWELL'"),
                        Text("title", 22, "two or three words, e.g. 'Keep set hours'"),
                        Text("body", 90, "one plain sentence that explains the tip"),
                    ),
                ),
                SlideLayout(
                    purpose="Tip 2: a two or three word headline and one plain sentence.",
                    fields=(
                        Text("kicker", 18, "a short hashtag topic tag in capitals, the same on every slide, e.g. '#SLEEPWELL'"),
                        Text("title", 22, "two or three words, e.g. 'Dim the screens'"),
                        Text("body", 90, "one plain sentence that explains the tip"),
                    ),
                ),
                SlideLayout(
                    purpose="Tip 3: a two or three word headline and one plain sentence.",
                    fields=(
                        Text("kicker", 18, "a short hashtag topic tag in capitals, the same on every slide, e.g. '#SLEEPWELL'"),
                        Text("title", 22, "two or three words, e.g. 'Cut late caffeine'"),
                        Text("body", 90, "one plain sentence that explains the tip"),
                    ),
                ),
                SlideLayout(
                    purpose="Tip 4: a two or three word headline and one plain sentence.",
                    fields=(
                        Text("kicker", 18, "a short hashtag topic tag in capitals, the same on every slide, e.g. '#SLEEPWELL'"),
                        Text("title", 22, "two or three words, e.g. 'Keep it cool'"),
                        Text("body", 90, "one plain sentence that explains the tip"),
                    ),
                ),
                SlideLayout(
                    purpose="Tip 5: the last tip, as a two or three word headline and one plain sentence ending on when to see a doctor if it fits.",
                    fields=(
                        Text("kicker", 18, "a short hashtag topic tag in capitals, the same on every slide, e.g. '#SLEEPWELL'"),
                        Text("title", 22, "two or three words, e.g. 'Ask for help'"),
                        Text("body", 90, "one plain sentence that explains the tip"),
                    ),
                ),
                SlideLayout(
                    purpose="Closing: a short, warm line asking the reader to save the post, set very large.",
                    fields=(
                        Text("kicker", 18, "a short hashtag topic tag in capitals, the same on every slide, e.g. '#SLEEPWELL'"),
                        Text("title", 34, "a short closing line in five to seven words, e.g. 'Don’t forget to save this post'"),
                    ),
                ),
            ),
        ),
        CarouselTemplate(
            key="circled",
            name="Circled Tips",
            description="Off-white with elegant serif headlines, a hand-drawn lime circle around a key word and each tip number, and a lime arrow button: a cover, four tips and a closing question.",
            tier=PlanTier.FREE,
            image_style=(
                "minimal flat illustration in dark grey (#333333) and lime green (#C1FF72), simple shapes, centred, on a "
                "plain off-white (#FAFAFA) background"
            ),
            slides=(
                SlideLayout(
                    purpose="Cover: the hook as one headline whose last word or two are circled in lime, with a small capitals subtitle.",
                    fields=(
                        Text("kicker", 24, "a short topic label in capitals, the same on every slide, e.g. 'HEART HEALTH 101'"),
                        Text("title", 40, "the headline without its last one or two words, e.g. 'Simple ways to protect your'"),
                        Text("quote", 14, "the last one or two words of the headline, circled, e.g. 'Heart'"),
                        Text("body", 34, "a short subtitle that leads into the tips, e.g. 'What you can start today'"),
                    ),
                ),
                SlideLayout(
                    purpose="Tip 1: a short headline and two plain sentences.",
                    fields=(
                        Text("kicker", 24, "a short topic label in capitals, the same on every slide, e.g. 'HEART HEALTH 101'"),
                        Text("title", 24, "two to four words, e.g. 'Move every day'"),
                        Text("body", 140, "two plain sentences that explain the tip"),
                    ),
                ),
                SlideLayout(
                    purpose="Tip 2: a short headline and two plain sentences.",
                    fields=(
                        Text("kicker", 24, "a short topic label in capitals, the same on every slide, e.g. 'HEART HEALTH 101'"),
                        Text("title", 24, "two to four words, e.g. 'Cut back on salt'"),
                        Text("body", 140, "two plain sentences that explain the tip"),
                    ),
                ),
                SlideLayout(
                    purpose="Tip 3: a short headline and two plain sentences.",
                    fields=(
                        Text("kicker", 24, "a short topic label in capitals, the same on every slide, e.g. 'HEART HEALTH 101'"),
                        Text("title", 24, "two to four words, e.g. 'Sleep seven to eight hours'"),
                        Text("body", 140, "two plain sentences that explain the tip"),
                    ),
                ),
                SlideLayout(
                    purpose="Tip 4: the last tip, as a short headline and two plain sentences ending on when to see a doctor if it fits.",
                    fields=(
                        Text("kicker", 24, "a short topic label in capitals, the same on every slide, e.g. 'HEART HEALTH 101'"),
                        Text("title", 24, "two to four words, e.g. 'Know your numbers'"),
                        Text("body", 140, "two plain sentences that explain the tip"),
                    ),
                ),
                SlideLayout(
                    purpose="Closing: one engaging question to the reader about the topic, set centred under a question mark.",
                    fields=(
                        Text("kicker", 24, "a short topic label in capitals, the same on every slide, e.g. 'HEART HEALTH 101'"),
                        Text("title", 80, "one question to the reader, e.g. 'Which of these small changes will you start this week?'"),
                    ),
                ),
            ),
        ),
        CarouselTemplate(
                    key="violet",
                    name="Violet Highlight",
                    description="Pale grey with bold headlines that open on a violet word, a tilted violet sticker and a progress tick down the edge: a cover, five tips and a closing line.",
                    tier=PlanTier.PRO,
                    image_style=(
                        "flat illustration in violet (#5E17EB) and lavender (#D6C8F2), simple rounded shapes, centred, on a plain "
                        "light grey (#F0F0F0) background"
                    ),
                    slides=(
                        SlideLayout(
                            purpose="Cover: the hook as a bold headline opening on a violet word, with one word on a sticker.",
                            fields=(
                                Text("kicker", 18, "a short topic hashtag, e.g. '#HEARTHEALTH'"),
                                Text("quote", 10, "the hook's first word, shown violet, e.g. 'Protect'"),
                                Text("title", 26, "the rest of the hook in Title Case, e.g. 'Your Heart Every Day'"),
                                Text("note", 12, "one or two words on a violet sticker that round off the hook, e.g. 'Habits'"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Tip 1: the first tip as a headline opening on an action verb, and one plain sentence.",
                            fields=(
                                Text("kicker", 18, "the same short hashtag as the cover, e.g. '#HEARTHEALTH'"),
                                Text("quote", 10, "the tip's first word, an action verb, shown violet, e.g. 'Move'"),
                                Text("title", 30, "the rest of the headline in Title Case, e.g. 'Your Body Most Days'"),
                                Text("body", 100, "one plain sentence that explains the tip"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Tip 2: the second tip as a headline opening on an action verb, and one plain sentence.",
                            fields=(
                                Text("kicker", 18, "the same short hashtag as the cover, e.g. '#HEARTHEALTH'"),
                                Text("quote", 10, "the tip's first word, an action verb, shown violet, e.g. 'Move'"),
                                Text("title", 30, "the rest of the headline in Title Case, e.g. 'Your Body Most Days'"),
                                Text("body", 100, "one plain sentence that explains the tip"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Tip 3: the third tip as a headline opening on an action verb, and one plain sentence.",
                            fields=(
                                Text("kicker", 18, "the same short hashtag as the cover, e.g. '#HEARTHEALTH'"),
                                Text("quote", 10, "the tip's first word, an action verb, shown violet, e.g. 'Move'"),
                                Text("title", 30, "the rest of the headline in Title Case, e.g. 'Your Body Most Days'"),
                                Text("body", 100, "one plain sentence that explains the tip"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Tip 4: the fourth tip as a headline opening on an action verb, and one plain sentence.",
                            fields=(
                                Text("kicker", 18, "the same short hashtag as the cover, e.g. '#HEARTHEALTH'"),
                                Text("quote", 10, "the tip's first word, an action verb, shown violet, e.g. 'Move'"),
                                Text("title", 30, "the rest of the headline in Title Case, e.g. 'Your Body Most Days'"),
                                Text("body", 100, "one plain sentence that explains the tip"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Tip 5: the last tip as a headline opening on an action verb, and one plain sentence.",
                            fields=(
                                Text("kicker", 18, "the same short hashtag as the cover, e.g. '#HEARTHEALTH'"),
                                Text("quote", 10, "the tip's first word, an action verb, shown violet, e.g. 'Move'"),
                                Text("title", 30, "the rest of the headline in Title Case, e.g. 'Your Body Most Days'"),
                                Text("body", 100, "one plain sentence that explains the tip, ending on when to see a doctor if it fits"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Ending: a short closing line for the reader, e.g. a reminder to save or share the post, with its last words on a sticker.",
                            fields=(
                                Text("kicker", 18, "the same short hashtag as the cover"),
                                Text("quote", 14, "the first one or two words of the closing line, shown violet, e.g. 'Don't forget'"),
                                Text("title", 16, "the next few words, e.g. 'to save'"),
                                Text("note", 12, "the last one or two words, on a violet sticker, e.g. 'this post'"),
                            ),
                        ),
                    ),
                ),
        CarouselTemplate(
            key="bloom",
            name="Soft Bloom",
            description="Warm light grey with an elegant serif headline and one italic phrase, a lime asterisk, an orange dot and a lilac flower: a cover and four tips in rounded outline boxes.",
            tier=PlanTier.PRO,
            image_style=(
                "soft flat illustration in lime (#CFE058), orange (#E07E3C) and lilac (#DDCBDF), simple rounded shapes, "
                "centred, on a plain warm light grey (#F0EEEE) background"
            ),
            slides=(
                SlideLayout(
                    purpose="Cover: the hook as one short headline that starts with an italic phrase.",
                    fields=(
                        Text("quote", 16, "the first one to three words, shown in italics, e.g. 'daily habits'"),
                        Text("title", 30, "the rest of the headline, e.g. 'for healthy, glowing skin'"),
                    ),
                ),
                SlideLayout(
                    purpose="Tip 1: a short headline that ends on an italic word, and a short paragraph.",
                    fields=(
                        Text("title", 16, "the first words of the headline, e.g. 'Cleanse Your'"),
                        Text("quote", 12, "the last one or two words, shown in italics, e.g. 'Skin'"),
                        Text("body", 190, "two or three plain sentences that explain the tip and why it helps"),
                    ),
                ),
                SlideLayout(
                    purpose="Tip 2: a short headline that ends on an italic word, and a short paragraph.",
                    fields=(
                        Text("title", 16, "the first words of the headline, e.g. 'Don't Forget to'"),
                        Text("quote", 12, "the last one or two words, shown in italics, e.g. 'Hydrate'"),
                        Text("body", 190, "two or three plain sentences that explain the tip and why it helps"),
                    ),
                ),
                SlideLayout(
                    purpose="Tip 3: a short headline that ends on an italic word, and a short paragraph.",
                    fields=(
                        Text("title", 16, "the first words of the headline, e.g. 'Put On'"),
                        Text("quote", 12, "the last one or two words, shown in italics, e.g. 'Sunscreen'"),
                        Text("body", 190, "two or three plain sentences that explain the tip and why it helps"),
                    ),
                ),
                SlideLayout(
                    purpose="Tip 4: the last tip, as a short headline that ends on an italic word, and a short paragraph.",
                    fields=(
                        Text("title", 16, "the first words of the headline, e.g. 'Remove Your'"),
                        Text("quote", 12, "the last one or two words, shown in italics, e.g. 'Makeup'"),
                        Text("body", 190, "two or three plain sentences, ending on when to see a doctor if it fits"),
                    ),
                ),
            ),
        ),
        CarouselTemplate(
            key="phone",
            name="Phone Frame",
            description="Dusty pink with a black phone on every slide and tall condensed capitals on its screen: a hook, what it can mean, a key fact, two reframes and a closing question.",
            tier=PlanTier.PRO,
            image_style=(
                "simple flat illustration in black (#0B0B0B) and dusty pink (#C9A9A9), clean lines, centred, on a plain "
                "dusty pink (#E3D4D4) background"
            ),
            slides=(
                SlideLayout(
                    purpose="Cover: the hook, a situation the reader recognises, in a few big words that trail off.",
                    fields=(
                        Text("kicker", 18, "a short hashtag for the topic, e.g. '#SUGARCHECK'"),
                        Text("title", 36, "the hook in four to six short words, e.g. 'When your report says prediabetes' (no closing dots: the design adds them)"),
                    ),
                ),
                SlideLayout(
                    purpose="What it can mean: a short heading and five short plain lines.",
                    fields=(
                        Text("kicker", 18, "the same hashtag as the cover"),
                        Text("title", 18, "two or three words, e.g. 'It can mean'"),
                    ),
                    items=Items(5, (Text("text", 42, "one short plain line"),), "five short lines on what the situation can mean"),
                ),
                SlideLayout(
                    purpose="The key fact: a short heading and one or two plain sentences.",
                    fields=(
                        Text("kicker", 18, "the same hashtag as the cover"),
                        Text("title", 18, "two or three words, e.g. 'Remember that'"),
                        Text("body", 140, "the one thing to remember, in one or two plain sentences"),
                    ),
                ),
                SlideLayout(
                    purpose="Reframe 1: a worried or unhelpful thought, and a healthier way to put it.",
                    fields=(
                        Text("kicker", 18, "the same hashtag as the cover"),
                        Text("title", 18, "a short lead-in, e.g. 'You can reframe'"),
                        Text("quote", 50, "the unhelpful thought in double quotes, e.g. '\"I can never eat sweets again\"'"),
                        Text("note", 6, "a linking word, e.g. 'To'"),
                        Text("body", 60, "the healthier thought in double quotes, e.g. '\"I can enjoy a small treat after a meal\"'"),
                    ),
                ),
                SlideLayout(
                    purpose="Reframe 2: another unhelpful thought, and a healthier way to put it.",
                    fields=(
                        Text("kicker", 18, "the same hashtag as the cover"),
                        Text("title", 18, "a short lead-in, e.g. 'You can reframe'"),
                        Text("quote", 50, "the unhelpful thought in double quotes, e.g. '\"I have no time to exercise\"'"),
                        Text("note", 6, "a linking word, e.g. 'To'"),
                        Text("body", 60, "the healthier thought in double quotes, e.g. '\"A 15 minute walk after meals counts\"'"),
                    ),
                ),
                SlideLayout(
                    purpose="Ending: a short question to the reader and one plain next step.",
                    fields=(
                        Text("kicker", 18, "the same hashtag as the cover"),
                        Text("title", 32, "a short question to the reader, e.g. 'When did you last check yours?'"),
                        Text("body", 60, "one plain next step, e.g. 'Ask about an HbA1c test at your next visit.'"),
                    ),
                ),
            ),
        ),
        CarouselTemplate(
                    key="sunrise",
                    name="Golden Principle",
                    description="Warm cream with a golden sun in thin rings moving across the slides, classic serif headlines and a ruled footer: a cover, three principles and a closing question.",
                    tier=PlanTier.PRO,
                    image_style=(
                        "soft flat illustration in golden yellow (#EAAE12) and near black, simple round shapes, centred, on a plain "
                        "warm cream (#F5EFE6) background"
                    ),
                    slides=(
                        SlideLayout(
                            purpose="Cover: the motto of the post as two or three very short sentences, and a short tagline.",
                            fields=(
                                Text("kicker", 18, "a short topic label in capitals, e.g. 'DAILY PRINCIPLE'"),
                                Text("title", 36, "two or three very short sentences in title case, e.g. 'Move More. Sit Less. Feel Better.'"),
                                Text("note", 42, "a short tagline that sums up the post, e.g. 'Small steps add up to a stronger heart'"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Principle 1: the first habit or idea, as a short serif headline and one or two plain sentences.",
                            fields=(
                                Text("kicker", 18, "the same short topic label as the cover, e.g. 'DAILY PRINCIPLE'"),
                                Text("title", 30, "three or four words in title case, e.g. 'Rest Is Part of Training'"),
                                Text("body", 110, "one or two plain sentences that explain the principle"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Principle 2: the second habit or idea, as a short serif headline and one or two plain sentences.",
                            fields=(
                                Text("kicker", 18, "the same short topic label as the cover, e.g. 'DAILY PRINCIPLE'"),
                                Text("title", 30, "three or four words in title case, e.g. 'Rest Is Part of Training'"),
                                Text("body", 110, "one or two plain sentences that explain the principle"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Principle 3: the third habit or idea, ending on when to see a doctor if it fits, as a short serif headline and one or two plain sentences.",
                            fields=(
                                Text("kicker", 18, "the same short topic label as the cover, e.g. 'DAILY PRINCIPLE'"),
                                Text("title", 30, "three or four words in title case, e.g. 'Rest Is Part of Training'"),
                                Text("body", 110, "one or two plain sentences that explain the principle"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Closing: a reflective question to the reader, set large.",
                            fields=(
                                Text("kicker", 18, "the same short topic label as the cover, e.g. 'DAILY PRINCIPLE'"),
                                Text("title", 70, "one question to the reader, e.g. 'What is one small way you can move more this week?'"),
                            ),
                        ),
                    ),
                ),
        CarouselTemplate(
                    key="note",
                    name="Note to Self",
                    description="Cream and orange slides cut by slanted bands running across the carousel, tall condensed serif headlines and a hand-drawn ring: a cover, three tips and a closing question.",
                    tier=PlanTier.PRO,
                    image_style=(
                        "simple flat illustration in warm orange (#E5733F) and cream, clean shapes, centred, on a plain cream "
                        "(#F3EFEC) background"
                    ),
                    slides=(
                        SlideLayout(
                            purpose="Cover: a short reminder to the reader as a headline, and a short phrase circled by hand.",
                            fields=(
                                Text("kicker", 16, "a short label in capitals, e.g. 'NOTE TO SELF'"),
                                Text("title", 28, "three or four words in title case, e.g. 'Rest Is Not a Reward'"),
                                Text("cta", 34, "a short phrase shown inside a hand-drawn ring, e.g. 'Sleep is part of your health plan'"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Tip 1: the first habit or fact, as a short condensed headline and two or three plain sentences.",
                            fields=(
                                Text("kicker", 16, "the same short label as the cover, e.g. 'NOTE TO SELF'"),
                                Text("title", 34, "three to five words in title case, e.g. 'Seven Hours Is the Floor'"),
                                Text("body", 150, "two or three plain sentences that explain the tip"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Tip 2: the second habit or fact, as a short condensed headline and two or three plain sentences.",
                            fields=(
                                Text("kicker", 16, "the same short label as the cover, e.g. 'NOTE TO SELF'"),
                                Text("title", 34, "three to five words in title case, e.g. 'Seven Hours Is the Floor'"),
                                Text("body", 150, "two or three plain sentences that explain the tip"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Tip 3: the third habit or fact, ending on when to see a doctor if it fits, as a short condensed headline and two or three plain sentences.",
                            fields=(
                                Text("kicker", 16, "the same short label as the cover, e.g. 'NOTE TO SELF'"),
                                Text("title", 34, "three to five words in title case, e.g. 'Seven Hours Is the Floor'"),
                                Text("body", 150, "two or three plain sentences that explain the tip"),
                            ),
                        ),
                        SlideLayout(
                            purpose="Closing: a reflective question to the reader, set large.",
                            fields=(
                                Text("kicker", 16, "the same short label as the cover, e.g. 'NOTE TO SELF'"),
                                Text("title", 80, "one question to the reader, e.g. 'What is one habit you could change tonight to sleep a little better?'"),
                            ),
                        ),
                    ),
                ),
    )
}


def get_template(key: str | None, slide_count: int | None = None) -> CarouselTemplate | None:
    """The template, laid out over `slide_count` slides (None = its own slides)."""
    template = TEMPLATES.get(key) if key else None
    return template.sized(slide_count) if template else None


# --- Prompting -----------------------------------------------------------------------------

def _text_line(t: Text) -> str:
    return f"{t.name} (under {t.max_chars} characters): {t.hint}"


def template_brief(template: CarouselTemplate) -> str:
    """What each slide of the template holds, for the content model."""
    lines = [
        f'The carousel uses the "{template.name}" template: exactly {len(template.slides)} slides, each with its '
        "own fixed layout, so fill every field below and keep inside each character limit (the boxes are a fixed "
        "size). Numbers are typical, widely accepted reference values only, never study results.",
    ]
    if template.design:
        lines.append(
            "Each field is a text box in an uploaded design. Its hint quotes the design's sample words, written "
            "about another subject: write about this carousel's topic instead, keeping the field's role and shape "
            "(about as long, the same number of lines, capitals where the sample has them). Never copy the sample "
            "words. No line breaks: the box wraps the words."
        )
    first_use: dict[int, int] = {}
    for i, slide in enumerate(template.slides):
        layout = template.layout_of(i)
        if layout in first_use:
            lines.append(
                f"Slide {i + 1} - the same layout as slide {first_use[layout] + 1} ({slide.purpose}), with its own new "
                "point: never repeat another slide's words"
            )
        else:
            first_use[layout] = i
            lines.append(f"Slide {i + 1} - {slide.purpose}")
        lines += [f"  - {_text_line(t)}" for t in slide.fields]
        for lst in slide.lists:
            lines.append(f"  - {lst.name}: exactly {lst.count} items, each under {lst.max_chars} characters: {lst.hint}")
        if slide.items:
            parts = "; ".join(_text_line(t) for t in slide.items.fields)
            points = f"; points: exactly {slide.items.points} short bullet points, each under 26 characters" if slide.items.points else ""
            lines.append(f"  - items: exactly {slide.items.count}, {slide.items.hint}. Each has {parts}{points}")
    return "\n".join(lines)


def template_images_brief(template: CarouselTemplate) -> str:
    slots = template.image_slots
    if not slots:
        return ""
    where = "; ".join(
        f"picture {k + 1} for slide {i + 1} ({template.slides[i].image_hint})" for k, (i, _) in enumerate(slots)
    )
    return (
        f"{len(slots)} picture spec{'s' if len(slots) > 1 else ''}, in English, in slide order ({where}). These are "
        "pictures inside the slide's design, not backgrounds: one clear subject that explains the slide's words, "
        f"filling its box edge to edge. Style for every one: {template.image_style}. No text, labels or numbers."
    )


def _string(max_chars: int) -> dict[str, Any]:
    return {"type": "string", "description": f"Under {max_chars} characters."}


def template_slides_schema(template: CarouselTemplate) -> dict[str, Any]:
    """The JSON schema of the template's slides: an object per slide, in order."""
    slides: dict[str, Any] = {}
    for i, slide in enumerate(template.slides):
        props: dict[str, Any] = {t.name: _string(t.max_chars) for t in slide.fields}
        for lst in slide.lists:
            props[lst.name] = {"type": "array", "items": _string(lst.max_chars)}
        if slide.items:
            item_props: dict[str, Any] = {t.name: _string(t.max_chars) for t in slide.items.fields}
            if slide.items.points:
                item_props["points"] = {"type": "array", "items": _string(26)}
            props["items"] = {
                "type": "array",
                "items": {"type": "object", "properties": item_props, "required": list(item_props)},
            }
        slides[f"slide_{i + 1}"] = {"type": "object", "properties": props, "required": list(props)}
    return {"type": "object", "properties": slides, "required": list(slides)}


def _clean(value: Any, limit: int) -> str:
    # The limit asked for, with room: an over-long field is kept, not cut mid-word, up to
    # the stored maximum (app/schemas/studio.py).
    return str(value or "").strip()[: max(limit * 2, 40)]


def design_words(boxes: list[dict]) -> tuple[str, str]:
    """A design slide's heading and body for the rest of the app: its title box (else its
    first content box) and its body box."""
    content = [b for b in boxes if b.get("role") == "content"]
    title = next((b for b in content if b.get("name") == "title"), content[0] if content else None)
    body = next((b for b in content if b.get("name") == "body" and b is not title), None)
    return (title or {}).get("text", "")[:160], (body or {}).get("text", "")[:500]


def design_slide(template: CarouselTemplate, index: int, given: dict[str, Any]) -> dict:
    """One slide of an uploaded design: its page and every box with its words."""
    from app.services.design_placeholders import slide_box

    page = template.layout_of(index)
    boxes = [
        slide_box(p, _clean(given.get(p["name"]), p["max_chars"]) if p["role"] == "content" else p.get("text", ""))
        for p in template.design[page]
    ]
    heading, body = design_words(boxes)
    return {"heading": heading, "body": body, "design": {"page": page, "aspect": template.design_aspect, "boxes": boxes}}


def parse_template_slides(template: CarouselTemplate, raw: dict[str, Any]) -> list[dict]:
    """The model's answer as stored slides: every layout field present (empty if missing),
    lists and items cut or padded to the layout's counts, heading/body mirrored."""
    if template.design:
        return [design_slide(template, i, raw.get(f"slide_{i + 1}") or {}) for i in range(len(template.slides))]
    slides: list[dict] = []
    for i, layout in enumerate(template.slides):
        given = raw.get(f"slide_{i + 1}") or {}
        fields: dict[str, Any] = {t.name: _clean(given.get(t.name), t.max_chars) for t in layout.fields}
        for lst in layout.lists:
            values = [_clean(v, lst.max_chars) for v in (given.get(lst.name) or [])][: lst.count]
            fields[lst.name] = values + [""] * (lst.count - len(values))
        if layout.items:
            items = []
            for item in (given.get("items") or [])[: layout.items.count]:
                item = item if isinstance(item, dict) else {}
                out = {t.name: _clean(item.get(t.name), t.max_chars) for t in layout.items.fields}
                if layout.items.points:
                    points = [_clean(p, 26) for p in (item.get("points") or [])][: layout.items.points]
                    out["points"] = points + [""] * (layout.items.points - len(points))
                items.append(out)
            while len(items) < layout.items.count:
                blank = {t.name: "" for t in layout.items.fields}
                if layout.items.points:
                    blank["points"] = [""] * layout.items.points
                items.append(blank)
            fields["items"] = items
        fields["image"] = None
        fields["layout"] = template.layout_of(i)
        slides.append(template_slide(fields))
    return slides


def template_slide(fields: dict[str, Any]) -> dict:
    """A stored template slide: its fields, with the title and body mirrored as the plain
    heading/body every other part of the app reads."""
    return {"heading": (fields.get("title") or "")[:160], "body": (fields.get("body") or "")[:500], "template": fields}


def slide_image_ids(slide: dict) -> list[int]:
    """Studio images a slide shows: its background and its template picture."""
    ids = [(slide.get("background_image") or {}).get("image_id"), ((slide.get("template") or {}).get("image") or {}).get("image_id")]
    return [i for i in ids if i is not None]
