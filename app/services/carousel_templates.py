"""The designed carousel templates: four fixed slide layouts each, with the fields every
layout shows. The web app draws them (src/lib/carouselTemplates.js and
src/components/templates/), the content model fills exactly these fields, and pictures
inside a slide are generated at their box's shape, in the template's illustration style.

A template slide is stored like any carousel slide - `heading` and `body` (so the mobile
app and exports still have the words) - plus `template`: the layout's fields. See
app/schemas/studio.py TemplateFields for the stored shape."""

from dataclasses import dataclass, field
from typing import Any

from app.models.enums import PlanTier

TEMPLATE_SLIDE_COUNT = 4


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

    @property
    def image_slots(self) -> list[tuple[int, str]]:
        """(slide index, aspect ratio) of every picture box, in slide order."""
        return [(i, s.image) for i, s in enumerate(self.slides) if s.image]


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
    )
}


def get_template(key: str | None) -> CarouselTemplate | None:
    return TEMPLATES.get(key) if key else None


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
    for i, slide in enumerate(template.slides):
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


def parse_template_slides(template: CarouselTemplate, raw: dict[str, Any]) -> list[dict]:
    """The model's answer as stored slides: every layout field present (empty if missing),
    lists and items cut or padded to the layout's counts, heading/body mirrored."""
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
