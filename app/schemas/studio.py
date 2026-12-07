from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, computed_field, field_validator, model_validator

from app.core.client_platform import ClientPlatform
from app.models.enums import Language, PlanTier
from app.schemas.doctor import DoctorProfile, PublicDoctorProfile
from app.schemas.project import ProjectOut
from app.schemas.settings import DoctorSettingsOut, HexColor
from app.services.caption_keywords import MAX_KEYWORD_LENGTH, MAX_KEYWORDS, is_english_keyword
from app.services.providers.storage.registry import get_storage_provider

Corner = Literal["tl", "tr", "bl", "br", "hidden"]

MAX_SLIDES = 10
MAX_STUDIO_IMAGES = 12
MAX_SLIDE_ELEMENTS = 60

# Every typeface the studio offers. The web app's src/lib/studioFonts.js holds the same list
# with each face's category, weights and body pairing; keep the two in step.
STUDIO_FONTS = (
    # Sans serif
    "Sora", "Manrope", "Inter", "Poppins", "Montserrat", "Raleway", "Nunito", "Work Sans", "DM Sans", "Outfit",
    "Plus Jakarta Sans", "Lexend", "Rubik", "Urbanist", "Figtree", "Space Grotesk", "Barlow", "Kanit", "Josefin Sans",
    "Quicksand", "Mulish", "Archivo", "Red Hat Display", "Lato", "Open Sans", "Source Sans 3", "Oswald", "Syne", "Unbounded",
    # Serif
    "Georgia", "Playfair Display", "Merriweather", "Lora", "Libre Baskerville", "DM Serif Display", "Cormorant Garamond",
    "EB Garamond", "Crimson Pro", "Fraunces", "Spectral", "Noto Serif", "Prata", "Abril Fatface", "Cinzel",
    # Slab
    "Bitter", "Roboto Slab", "Zilla Slab", "Arvo", "Alfa Slab One",
    # Display
    "Bebas Neue", "Anton", "Righteous", "Bungee", "Archivo Black", "Russo One", "Fredoka", "Baloo 2", "Comfortaa",
    "Titan One", "Lilita One", "Passion One",
    # Handwriting
    "Caveat", "Kalam", "Patrick Hand", "Shadows Into Light", "Amatic SC", "Indie Flower", "Permanent Marker",
    "Architects Daughter",
    # Script
    "Pacifico", "Lobster", "Dancing Script", "Satisfy", "Great Vibes", "Sacramento", "Courgette",
    # Monospace
    "Space Mono", "JetBrains Mono", "IBM Plex Mono", "Courier Prime",
)
FontFamily = Literal[STUDIO_FONTS]  # type: ignore[valid-type]


class StudioAccessOut(BaseModel):
    """What a client should do when the doctor taps "Content Studio"."""

    available: bool
    platform: ClientPlatform
    message: str | None
    """Shown to the doctor when `available` is false - tells them to use the web app."""
    web_url: str


class TemplateBackground(BaseModel):
    kind: Literal["template"] = "template"


class SolidBackground(BaseModel):
    kind: Literal["solid"]
    color: HexColor


class GradientBackground(BaseModel):
    kind: Literal["gradient"]
    from_color: HexColor
    to_color: HexColor
    angle: int = Field(default=135, ge=0, le=360)


class StudioDesign(BaseModel):
    """How every slide of the project looks, in every language, on canvas and in exports."""

    background: TemplateBackground | SolidBackground | GradientBackground = Field(
        default_factory=TemplateBackground, discriminator="kind"
    )
    text_color: Literal["auto"] | HexColor = "auto"
    """"auto" = white on dark backgrounds, ink on light ones."""
    font_family: FontFamily = "Sora"
    font_size: int = Field(default=27, ge=16, le=48)
    """Heading size in px on the 400px-wide editing canvas; exports scale it to 1080px."""
    photo_position: Corner = "br"
    logo_position: Corner = "tr"
    doctor_name: bool = True
    """Whether the slides carry the doctor's name. The closing slide always does."""
    closing_slide: bool = True
    """Every carousel ends on one closing slide: the doctor's contact details and a call to
    action. The clients draw it from the profile and `closing_cta`; it is never stored as a
    slide and doesn't count toward MAX_SLIDES."""
    closing_cta: str | None = Field(default=None, max_length=120)
    """The closing slide's call to action. Null = the clients' default ("Book your consultation today")."""

    @model_validator(mode="after")
    def _photo_and_logo_need_their_own_corner(self) -> "StudioDesign":
        if self.photo_position != "hidden" and self.photo_position == self.logo_position:
            raise ValueError("The doctor photo and the clinic logo can't share a corner.")
        return self


class SlideLayout(BaseModel):
    """The text box: top-left as a percentage of the canvas, plus its size once resized."""

    x: float = Field(ge=0, le=100)
    y: float = Field(ge=0, le=100)
    w: float | None = Field(default=None, ge=10, le=100)
    """Box width as a percentage of the canvas (side handles). Null = the template's width."""
    scale: float = Field(default=1, ge=0.5, le=2.5)
    """Text size on this slide relative to the design's font size (corner handles)."""


class SlideTextStyle(BaseModel):
    bold: bool = False
    italic: bool = False
    underline: bool = False


class SlideBackgroundImage(BaseModel):
    """A studio image drawn behind this slide's text, cropped to fill the canvas - or, with
    `span` > 1, one part of a panorama laid across `span` neighbouring slides."""

    image_id: int
    """A ProjectStudioImage of this project (StudioWorkspaceOut.background_images)."""
    overlay: int = Field(default=40, ge=0, le=80)
    """Tint over the photo, in percent, so the text stays readable."""
    tone: Literal["dark", "light"] = "dark"
    """Tint colour: dark (ink, white text) or light (white, ink text) - "auto" text follows it."""
    span: int = Field(default=1, ge=1, le=MAX_SLIDES)
    """How many side-by-side slides the image is spread across (1 = this slide only)."""
    part: int = Field(default=0, ge=0, lt=MAX_SLIDES)
    """Which of those slides this is, from 0 (the image's left end)."""

    @model_validator(mode="after")
    def _part_inside_span(self) -> "SlideBackgroundImage":
        if self.part >= self.span:
            raise ValueError("A background's part must be inside its span.")
        return self


class TemplateImage(BaseModel):
    """The picture inside a template slide (not its background): a studio image."""

    image_id: int


class TemplateItem(BaseModel):
    """One entry of a template slide's list: a reading, step, card, row or band. Which of
    the fields a layout shows is set by app/services/carousel_templates.py."""

    label: str = Field(default="", max_length=80)
    title: str = Field(default="", max_length=120)
    text: str = Field(default="", max_length=240)
    value: str = Field(default="", max_length=40)
    unit: str = Field(default="", max_length=24)
    points: list[str] = Field(default_factory=list, max_length=6)


class TemplateFields(BaseModel):
    """A designed template slide's own fields."""

    layout: int | None = Field(default=None, ge=0, le=20)
    """Which of the template's layouts the slide is drawn in (a longer carousel repeats the
    middle ones). None = the layout at the slide's own position (carousels made before)."""

    kicker: str = Field(default="", max_length=80)
    title: str = Field(default="", max_length=160)
    body: str = Field(default="", max_length=400)
    items_label: str = Field(default="", max_length=80)
    quote: str = Field(default="", max_length=260)
    cta: str = Field(default="", max_length=160)
    note: str = Field(default="", max_length=260)
    flow: list[str] = Field(default_factory=list, max_length=4)
    columns: list[str] = Field(default_factory=list, max_length=3)
    items: list[TemplateItem] = Field(default_factory=list, max_length=8)
    image: TemplateImage | None = None


class SlideElement(BaseModel):
    """A template's decorative element as the doctor moved or restyled it on one slide. The
    web app draws it; the server only stores it."""

    dx: float = Field(default=0, ge=-100, le=100)
    """Horizontal offset, as a percentage of the canvas width."""
    dy: float = Field(default=0, ge=-100, le=100)
    """Vertical offset, as a percentage of the canvas height."""
    scale: float = Field(default=1, ge=0.3, le=3)
    hidden: bool = False
    color: HexColor | None = None
    text: str | None = Field(default=None, max_length=300)
    """Replaces a decorative text (a badge, a label)."""
    font: str | None = Field(default=None, max_length=60, pattern=r"^[A-Za-z0-9 ]+$")
    """A typeface the doctor picked for a text on a template slide (a Google font name)."""
    size: float | None = Field(default=None, ge=6, le=240)
    """That text's size, in the template's canvas pixels."""


ElementKey = Annotated[str, StringConstraints(max_length=40, pattern=r"^[a-z0-9_-]+$")]


def _https_only(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    if not value.startswith("https://") or len(value) > 2048 or any(c.isspace() for c in value):
        raise ValueError("must be an https URL")
    return value


HttpsUrl = Annotated[str, AfterValidator(_https_only)]


class DesignBox(BaseModel):
    """One text box of an uploaded design's slide (app/services/design_placeholders.py):
    where and how its words are drawn, and the words. The web app draws it; positions are
    fractions of the page, sizes fractions of its width."""

    id: str = Field(max_length=16, pattern=r"^p\d{1,2}-\d{1,3}$")
    role: Literal["content", "brand"]
    name: str = Field(max_length=24, pattern=r"^[a-z][a-z0-9_]*$")
    source: Literal["doctor_name", "clinic_name", "phone", "clinic_address"] | None = None
    x: float = Field(ge=-0.5, le=1.5)
    y: float = Field(ge=-0.5, le=1.5)
    w: float = Field(gt=0, le=2)
    h: float = Field(gt=0, le=2)
    angle: float = Field(default=0, ge=-180, le=180)
    font: FontFamily = "Inter"
    weight: int = Field(default=400, ge=100, le=900)
    italic: bool = False
    size: float = Field(ge=0.005, le=0.4)
    line_height: float = Field(default=1.2, ge=0.6, le=3)
    color: HexColor = "#000000"
    align: Literal["left", "center", "right"] = "left"
    uppercase: bool = False
    text: str = Field(default="", max_length=800)


class DesignSlideFields(BaseModel):
    """A slide made with an uploaded design: which page of it is behind the slide (its
    background_image), and the text boxes drawn over it."""

    page: int = Field(ge=0, lt=MAX_SLIDES)
    aspect: float = Field(default=1.25, ge=0.5, le=2.5)
    """The page's height over its width: the slide is drawn at this shape."""
    boxes: list[DesignBox] = Field(default_factory=list, max_length=40)


class StudioSlide(BaseModel):
    heading: str = Field(max_length=160)
    body: str = Field(default="", max_length=500)
    image_url: HttpsUrl | None = None
    """Kept for older drafts; only an https URL is accepted (never javascript:, data: or http:)."""
    layout: SlideLayout | None = None
    """Null = the template's default text position."""
    background_image: SlideBackgroundImage | None = None
    """Null = the design's shared background."""
    text_style: SlideTextStyle | None = None
    """Bold / italic / underline for this slide's heading and body. Null = regular."""
    template: TemplateFields | None = None
    """A designed template's fields (projects made with one); heading/body mirror its
    title and body."""
    elements: dict[ElementKey, SlideElement] = Field(default_factory=dict, max_length=MAX_SLIDE_ELEMENTS)
    """The template's decorative elements the doctor moved, resized, recoloured or hid, by key."""

    design: DesignSlideFields | None = None
    """An uploaded design's page and text boxes (projects made with one); heading/body
    mirror its title and body boxes."""

    @model_validator(mode="after")
    def _mirror_template_words(self) -> "StudioSlide":
        if self.template is not None:
            self.heading, self.body = self.template.title[:160], self.template.body[:500]
        elif self.design is not None:
            from app.services.carousel_templates import design_words

            self.heading, self.body = design_words([b.model_dump() for b in self.design.boxes])
        return self


class StudioContent(BaseModel):
    """One language's editable carousel and caption."""

    slides: list[StudioSlide] = Field(min_length=1, max_length=MAX_SLIDES)
    caption: str = Field(max_length=2200)
    hashtags: list[str] = Field(default_factory=list, max_length=30)


class StudioSaveRequest(StudioContent):
    """"Save to project": one language's slides and caption plus the shared design and
    template, applied together or not at all."""

    language: Language
    design: StudioDesign
    template_id: int | None = None


class LanguageRequest(BaseModel):
    language: Language


class CaptionRegenerateRequest(LanguageRequest):
    """Regenerate on the studio's caption: the language, and the doctor's own search keywords
    to write the new caption around (English only, whatever the language). None keeps the
    keywords from the doctor's profile."""

    keywords: list[str] | None = Field(default=None, max_length=MAX_KEYWORDS)

    @field_validator("keywords")
    @classmethod
    def _english_keywords(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        cleaned = list(dict.fromkeys(" ".join(v.split()) for v in values if v and v.strip()))
        for keyword in cleaned:
            if len(keyword) > MAX_KEYWORD_LENGTH or not is_english_keyword(keyword):
                raise ValueError(f"Keywords are written in English, up to {MAX_KEYWORD_LENGTH} characters: {keyword!r}")
        return cleaned


class BackgroundRegenerateRequest(BaseModel):
    """"Regenerate background": the language being edited and its current (maybe unsaved)
    slides, which the new backgrounds are designed for."""

    language: Language
    slides: list[StudioSlide] = Field(min_length=1, max_length=MAX_SLIDES)


class StudioTemplateOut(BaseModel):
    id: int
    name: str
    description: str
    required_tier: PlanTier
    unlocked: bool
    layout: str | None = None
    """A designed template's key (carouselTemplates.js), or None for a plain one."""


class StudioImageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    storage_key: str = Field(exclude=True)
    original_filename: str | None
    generated: bool = False
    """An AI background made with the carousel, rather than the doctor's upload."""

    @computed_field
    @property
    def url(self) -> str:
        """A fresh displayable URL (presigned on S3) generated per read, never stored."""
        return get_storage_provider().get_display_url(self.storage_key)


class StudioVariantOut(BaseModel):
    language: Language
    is_base: bool
    """The project's own language - its content lives in the project's assets."""
    exists: bool
    locked: bool
    """True when the doctor's plan doesn't include this language."""


class StudioWorkspaceOut(BaseModel):
    """Everything the web editor needs, in one call."""

    project: ProjectOut
    doctor: DoctorProfile | PublicDoctorProfile
    """Name, credential, clinic, photo and logo URLs for the branded lockup. On the public
    approval page, only the profile's public part (PublicDoctorProfile)."""
    settings: DoctorSettingsOut
    """Brand preferences (palette, typeface, watermark position), disclaimer and citations."""
    source_line: str | None = None
    """"Source: <publisher> - <url>" when the project came from a real news article, for the
    studio's "Include sources" switch; None when there is no source to cite."""
    keyword_suggestions: list[str] = []
    """English location keywords from the doctor's profile ("Cardiologist in Pune"), offered
    for the caption's keywords line."""
    design: StudioDesign
    """Saved design, or the defaults (logo corner from Brand preferences)."""
    content: dict[Language, StudioContent] = {}
    """Editable content per language: the base language and every generated variant."""
    variants: list[StudioVariantOut] = []
    templates: list[StudioTemplateOut] = []
    """Templates for the project's content type, with the doctor's unlock state. A project
    made in a designed template is offered only that one (its slides are that layout)."""
    template_layout: str | None = None
    """The designed template the carousel is drawn in, or None for the plain design."""
    background_images: list[StudioImageOut] = []
    """The project's uploaded background images, oldest first."""


class PictureRegenerateRequest(BaseModel):
    """"Regenerate image" on one template slide's picture: the language being edited, its
    current (maybe unsaved) slides, and which slide's picture to make again."""

    language: Language
    slides: list[StudioSlide] = Field(min_length=1, max_length=MAX_SLIDES)
    slide_index: int = Field(ge=0, lt=MAX_SLIDES)


class StudioPictureOut(BaseModel):
    """The workspace with the new picture in its library; put `image` on the slide's
    template picture. Like any studio edit, Save applies it."""

    workspace: "StudioWorkspaceOut"
    image: TemplateImage


class StudioBackgroundsOut(BaseModel):
    """The workspace with the new backgrounds in its library, plus where each goes: put
    `slide_backgrounds[i]` on slide i of the draft. Like any studio edit, Save applies it."""

    workspace: StudioWorkspaceOut
    slide_backgrounds: list[SlideBackgroundImage]


PictureRegenerateRequest.model_rebuild()
StudioPictureOut.model_rebuild()
