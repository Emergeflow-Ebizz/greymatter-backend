import re
from dataclasses import dataclass, field
from typing import Any, Literal

from app.services.specialty_guidance import specialty_notes

IMAGE_ASPECT_RATIO = "4:5"
"""A single image (post, image set) is 4:5 portrait: the web app shows slides, posts and
image grids in 4:5 frames, and it is Instagram's tallest feed format."""

DEFAULT_NEGATIVE_PROMPT = (
    "text, lettering, watermark, logo, doctor, white coat, stethoscope, hospital corridor, consultation room, "
    "generic stock photo pose, distorted hands, extra fingers, graphic or disturbing imagery, gore, close-up needles, "
    "identifiable patient likeness"
)

ScriptLength = Literal["reel", "video"]
"""A reel runs at most REEL_SECONDS; a video script is the longer explainer, as long as the
doctor chose (DEFAULT_VIDEO_SECONDS when they didn't)."""

REEL_SECONDS = 60
"""A reel's longest run: one minute. Its beats are fitted to end here."""
REEL_WORDS, REEL_MAX_WORDS = 130, 140
"""About this many spoken words fill a reel, and never more than the second number."""
EXPANDED_REEL_SECONDS = 90
"""How long "Expand on this idea" may grow a reel. Regenerating writes a fresh one of
REEL_SECONDS again."""

DEFAULT_VIDEO_SECONDS = 90
MIN_VIDEO_SECONDS = 30
MAX_VIDEO_SECONDS = 300
# A carousel's slides, as the doctor chooses on the create page; the closing contact slide
# is added on top and isn't counted. A designed template always has its own four.
DEFAULT_CAROUSEL_SLIDES = 4
MIN_CAROUSEL_SLIDES = 2
MAX_CAROUSEL_SLIDES = 10
_WORDS_PER_SECOND = 2.2  # about 130 spoken words a minute, the pace of a doctor explaining


def spoken_words(beats: list[dict[str, Any]]) -> int:
    """The words a script's beats say out loud."""
    return sum(len(str(b.get("text") or "").split()) for b in beats)


def script_seconds(beats: list[dict[str, Any]]) -> int | None:
    """When the last beat ends ("45-60s" -> 60), or None when it can't be read."""
    match = _TIME_RANGE.match(str(beats[-1].get("t", ""))) if beats else None
    return round(float(match.group(2))) if match else None


def seconds_for_words(words: int) -> int:
    """How long that many words take to say, at a doctor's explaining pace."""
    return round(words / _WORDS_PER_SECOND)


def words_for_seconds(seconds: int) -> int:
    return int(seconds * _WORDS_PER_SECOND)


def video_beat_labels(seconds: int) -> list[str]:
    """The beats a video script of this length is built from: short ones keep to the reel's
    five, longer ones have room to explain why and to correct a common mistake."""
    if seconds <= 45:
        return ["Hook", "Problem", "Payoff", "Proof", "CTA"]
    if seconds <= 120:
        return ["Hook", "Problem", "Why it happens", "What to do", "Proof", "Recap", "CTA"]
    return ["Hook", "Problem", "Why it happens", "Warning signs", "What to do", "Common mistake", "Proof", "Recap", "CTA"]


def video_word_range(seconds: int) -> tuple[int, int, int]:
    """(about, at least, at most) spoken words for a script of this length."""
    about = round(seconds * _WORDS_PER_SECOND)
    return about, round(about * 0.9), round(about * 1.12)


def duration_label(seconds: int) -> str:
    """90 -> "1 min 30 s", 120 -> "2 min", 45 -> "45 s"."""
    minutes, rest = divmod(seconds, 60)
    if not minutes:
        return f"{rest} s"
    return f"{minutes} min" + (f" {rest} s" if rest else "")


_TIME_RANGE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*s?\s*[-–]\s*(\d+(?:\.\d+)?)\s*s?\s*$")


def fit_beat_times(beats: list[dict[str, Any]], seconds: int) -> list[dict[str, Any]]:
    """The beats' time ranges stretched or squeezed so the script ends exactly at `seconds`,
    keeping each beat's share of the time. Left as written when a range can't be read."""
    ranges = [_TIME_RANGE.match(str(b.get("t", ""))) for b in beats]
    if not beats or not all(ranges):
        return beats
    end = float(ranges[-1].group(2))
    if end <= 0 or round(end) == seconds:
        return beats
    scale = seconds / end
    out = []
    for beat, match in zip(beats, ranges, strict=True):
        start, stop = round(float(match.group(1)) * scale), round(float(match.group(2)) * scale)
        out.append({**beat, "t": f"{start}-{stop}s"})
    out[-1]["t"] = f"{round(float(ranges[-1].group(1)) * scale)}-{seconds}s"
    return out

# A carousel's backgrounds are wide panoramas, each spread across several 4:5 slides, so
# the design runs on from one slide to the next. Slides per panorama -> its aspect ratio
# (a 4:5 slide is 0.8 wide: 2 slides = 1.6, 3 = 2.4, 4 = 3.2; the widest FLUX frame is 21:9).
PANORAMA_ASPECT = {1: IMAGE_ASPECT_RATIO, 2: "3:2", 3: "21:9", 4: "21:9"}
MAX_SLIDES_PER_PANORAMA = 4


def carousel_background_groups(slide_count: int) -> list[tuple[int, int]]:
    """(first slide index, slides) for each background panorama of a carousel: as few
    panoramas as possible, at most 4 slides each, split evenly (5 -> 3+2, 8 -> 4+4).
    A one-slide carousel gets a plain 4:5 image."""
    if slide_count <= 0:
        return []
    groups = -(-slide_count // MAX_SLIDES_PER_PANORAMA)
    sizes = [slide_count // groups + (1 if i < slide_count % groups else 0) for i in range(groups)]
    out, start = [], 0
    for size in sizes:
        out.append((start, size))
        start += size
    return out


@dataclass(frozen=True)
class ImageSpec:
    """Everything FLUX (or any image model) needs to render one image - nothing else.

    Deliberately excludes anything about the doctor, account, or request context: no
    user id, email, subscription tier, or database identifiers belong here.
    """

    subject: str
    medical_context: str
    visual_concept: str
    style: str
    composition: str
    aspect_ratio: str = IMAGE_ASPECT_RATIO
    """Set by the app, never by the content model: 4:5, or a panorama's PANORAMA_ASPECT."""
    negative_prompt: str = DEFAULT_NEGATIVE_PROMPT
    """Things the image must not show, as a plain list (not "no X" phrases)."""
    panels: int = 1
    """How many slides this image is spread across (a carousel panorama), else 1."""
    seed: int | None = None
    """Shared by a carousel's panoramas so they read as one visual world."""


@dataclass(frozen=True)
class RenderedImage:
    """A generated image's bytes, before the caller stores it."""

    data: bytes
    content_type: str

    @property
    def extension(self) -> str:
        return {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}.get(self.content_type, "png")


@dataclass(frozen=True)
class CarouselSlide:
    heading: str
    body: str


@dataclass(frozen=True)
class CarouselContent:
    """One text-model call's worth of output: slide copy plus one background panorama spec
    per carousel_background_groups() group, in order, ready to hand to the image provider."""

    slides: list[CarouselSlide] = field(default_factory=list)
    image_specs: list[ImageSpec] = field(default_factory=list)


@dataclass(frozen=True)
class ContentIdea:
    """One of the ideas the doctor chooses from on the create page: a working title, the
    opening line, and what the content covers. The accepted one is the project's plan."""

    title: str
    hook: str
    plan: str


def clinic_locality(address: str | None) -> str:
    """The area and city from a clinic address ("12 MG Road, Kothrud, Pune 411038" ->
    "Kothrud, Pune"): the street line, PIN codes and the country are left out."""
    parts = [re.sub(r"\b\d{3}\s?\d{3}\b", "", p).strip(" .-") for p in re.split(r"[,\n]", address or "")]
    parts = [p for p in parts if p and p.lower() != "india" and not p.isdigit()]
    if len(parts) > 2:
        parts = parts[1:]  # the street line
    return ", ".join(parts[-3:])


def doctor_brief(
    specialization: str | None = None,
    sub_speciality: str | None = None,
    credential: str | None = None,
    clinic_name: str | None = None,
    clinic_address: str | None = None,
    patient_mix: str | None = None,
) -> str:
    """Who the content goes out under, for generation_background: what the doctor
    practises, where, and the patients they see. Empty when the profile says nothing."""
    lines = []
    practice = ", ".join(x.strip() for x in (specialization, sub_speciality) if x and x.strip())
    if practice:
        lines.append(f"Practice: {practice}" + (f" ({credential.strip()})" if credential and credential.strip() else ""))
    place = clinic_locality(clinic_address)
    if clinic_name and clinic_name.strip():
        lines.append(f"Clinic: {clinic_name.strip()}" + (f", {place}" if place else ""))
    elif place:
        lines.append(f"Clinic area: {place}")
    if patient_mix and patient_mix.strip():
        lines.append(f"Patients they mostly see: {patient_mix.strip()}")
    notes = specialty_notes(specialization)
    if notes:
        lines.append(f"Writing for this specialty: {notes}")
    return "\n".join(lines)


def generation_background(article: str = "", plan: str = "", doctor: str = "") -> str:
    """The `background` passed to the content provider: the doctor it goes out under (see
    doctor_brief), the plan the doctor approved and the news article a weekly-plan topic
    came from, each labelled so the model knows how to use it. Empty when there is none."""
    parts = []
    if doctor.strip():
        parts.append(
            "The doctor this content goes out under. Fit it to their practice, their patients and where they "
            "live (local everyday details, the questions these patients bring), but don't name the doctor, the "
            "clinic or its address in the copy: the app adds the doctor's own branding and contact details:\n"
            + doctor.strip()
        )
    if plan.strip():
        parts.append(
            "The content plan the doctor approved. Follow its angle, hook and points, in your own words:\n"
            + plan.strip()
        )
    if article.strip():
        parts.append(
            "The news article this topic came from. Use it for context only: don't quote its numbers and "
            "don't name the article:\n" + article.strip()
        )
    return "\n\n".join(parts)


@dataclass(frozen=True)
class TemplateCarousel:
    """A carousel made in a designed template: its stored slides (each with its layout's
    fields) and one picture spec per picture box, in slide order, already at the box's
    aspect ratio (carousel_templates.CarouselTemplate.image_slots)."""

    slides: list[dict] = field(default_factory=list)
    image_specs: list[ImageSpec] = field(default_factory=list)


@dataclass(frozen=True)
class NewsArticle:
    """A single real news-provider result. Fields are pass-through provenance, not
    generated - a topic is only ever the `title` of one of these, never invented."""

    title: str
    description: str
    source: str
    url: str
    published_at: str

    def __post_init__(self) -> None:
        # The link is shown to doctors and printed in captions: only a plain https URL is kept.
        url = (self.url or "").strip()
        if not url.startswith("https://") or len(url) > 2048 or any(c.isspace() for c in url):
            object.__setattr__(self, "url", "")


@dataclass(frozen=True)
class WeeklyPlanAssignment:
    """Claude picks and orders the input NewsArticles (`source_index` names the one a day
    uses) and writes two short texts for each day: `topic`, the medical patient-education
    topic the article points to (never its headline), and `label`, a display label. An
    empty topic falls back to the article's title."""

    day_index: int
    source_index: int
    label: str
    topic: str = ""


@dataclass(frozen=True)
class ContentPackage:
    """One text-model call's worth of output for an entire project: every asset's text
    content, plus every image spec the project needs, generated together so image
    generation never has to go back to the text model per-asset.

    Only the parts for the project's assets are filled (see PACKAGE_PARTS): the rest stay
    empty, so a Carousel project never pays for a script or a post image."""

    strategy_text: str = ""
    caption: str = ""
    hashtags: list[str] = field(default_factory=list)
    reel_script: dict[str, Any] = field(default_factory=dict)
    """The short (at most REEL_SECONDS) script for the Reel asset."""
    video_script: dict[str, Any] = field(default_factory=dict)
    """The longer (about 75-90 seconds) script for the Video script asset."""
    carousel_slides: list[CarouselSlide] = field(default_factory=list)
    carousel_image_specs: list[ImageSpec] = field(default_factory=list)
    """The carousel's background panoramas, one per carousel_background_groups() group -
    or, for a designed template, one picture per picture box (TemplateCarousel)."""
    carousel_template_slides: list[dict] = field(default_factory=list)
    """A designed template's stored slides (carousel_templates.parse_template_slides),
    instead of carousel_slides."""
    generic_image_specs: list[ImageSpec] = field(default_factory=list)
    """For the standalone "Images" asset (a handful of supporting images)."""
    post_image_spec: ImageSpec | None = None
    """The background of the single-image "Post" asset."""
    post_heading: str = ""
    post_body: str = ""
    """The words drawn over the post's background."""


@dataclass(frozen=True)
class ReferenceImage:
    """An image the doctor attached on Create (scan, chart, clinic photo) to steer the
    visuals. Passed to the text model alongside the request so its image specs can
    reflect it - raw bytes plus the media type, nothing about the doctor or account."""

    media_type: str
    """One of image/png, image/jpeg, image/webp."""
    data: bytes
