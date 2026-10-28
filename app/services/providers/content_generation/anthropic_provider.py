import base64
import secrets
from collections.abc import Collection, Sequence
from typing import Any

import anthropic

from app.models.enums import AssetKey
from app.services.providers.common import (
    IMAGE_ASPECT_RATIO,
    PANORAMA_ASPECT,
    CarouselContent,
    CarouselSlide,
    ContentIdea,
    ContentPackage,
    ImageSpec,
    carousel_background_groups,
    NewsArticle,
    ReferenceImage,
    DEFAULT_VIDEO_SECONDS,
    ScriptLength,
    TemplateCarousel,
    duration_label,
    fit_beat_times,
    video_beat_labels,
    video_word_range,
    WeeklyPlanAssignment,
)
from app.services.carousel_templates import (
    CarouselTemplate,
    parse_template_slides,
    template_brief,
    template_images_brief,
    template_slides_schema,
)
from app.services.providers.content_generation.base import ALL_ASSETS, ContentGenerationProvider

_DEFAULT_MODEL = "claude-sonnet-5-5"
# Non-streaming requests: high enough that adaptive thinking plus the largest tool input
# (the full content package) never truncates, low enough to stay well inside HTTP timeouts.
_DEFAULT_MAX_TOKENS = 16000


class AnthropicGenerationError(RuntimeError):
    """The model answered, but not with the requested tool call (refusal, truncation, or
    plain text) - surfaced as one error type so callers don't parse API responses."""

_SYSTEM_PROMPT = """\
You are the content-generation engine behind DoCore, a tool that helps doctors turn \
real health topics into patient-education marketing material - carousels, single posts, \
reels, video scripts, and captions - for Instagram and Facebook.

Audience and voice:
- You are writing for the audience each request names (patients, a group of patients, \
their families or the public), never for clinicians. Use plain, accessible language. Avoid \
jargon; when a clinical term is necessary, explain it in the same sentence.
- The audience and tone in each request are the doctor's choice, and they must be visible \
in the result: who the copy speaks to, what it assumes they know and worry about, its \
examples and its call to action follow the audience; its register, pace and angle follow \
the tone. Two requests that differ only in audience or tone must read clearly differently. \
Keep copy concise - this is social content, not an article.
- When a target language is given (e.g. Hindi, Marathi), write the patient-facing copy \
(slides, captions, scripts) in that language and its native script, not just a label in \
English. Image specs are the exception: always write them in English, because the image \
model only understands English.
- Hashtags always start with # and contain no spaces.
- Don't write a disclaimer such as "this is general information, not medical advice": \
the app adds the doctor's own disclaimer to every caption. Spend the words on the content.

Sounding human (every word a patient reads or hears: hooks, slides, captions, scripts):
- Write the way a good doctor talks to one patient across the desk: warm, plain and \
direct. Use "you", contractions and everyday words. Mix short sentences with a few \
slightly longer ones, so it reads like speech, not a brochure.
- Be specific. One concrete detail the reader recognises from their own day (the \
afternoon chai with two biscuits, the salt shaker on the dining table, skipping the \
evening walk when it rains) does more than any general statement.
- Avoid the phrases that make copy sound machine-written: "Did you know", "In today's \
fast-paced world", "Let's dive in", "Here's the thing", "It's important to note", \
"Remember,", "game-changer", "unlock", "empower", "journey", "navigate", "delve", \
"crucial", "holistic", "a testament to", "it's not just X, it's Y", and lists of three \
adjectives.
- No em dashes, no exclamation marks in a row, no stack of rhetorical questions, and at \
most one emoji in a caption (none on slides or in scripts).
- Don't open by restating the topic as a title ("Diabetes awareness: what you need to \
know"). Start where the reader already is.

Medical safety (non-negotiable):
- Everything you write is educational and general-awareness content, never individual \
medical advice, a diagnosis, or a treatment recommendation. Do not tell a reader what \
they personally have or should do about it.
- Do not state unverified statistics, outcomes, or claims of a cure. If a number or claim \
would need a citation, phrase it as general, widely-accepted guidance instead of a \
specific stat you invented.
- Every piece of content should, where it fits naturally, nudge the reader to consult \
their own doctor rather than self-manage based on the post alone.
- Never fabricate a patient story, testimonial, or named individual. Never include any \
detail that could identify a real patient.
- Avoid fear-based or alarmist framing. Inform calmly; don't scare.

Grounding:
- When you are given source material (e.g. real news articles for a weekly content \
calendar), you may only select, order, and label from what you were given - never invent \
a topic, article, or source that wasn't provided.
- When a request includes background from the news article a topic came from, use it so \
the content explains that story accurately. Don't repeat its figures, percentages or study \
numbers, and don't name or cite the article: the app adds the source line itself.
- Image specs you produce are instructions for a separate image-generation model, not for \
a person. Each one must contain only the visual information that model needs (subject, \
medical context, visual concept, style, composition, negative prompt) and must never \
contain patient-identifying details, account data, or anything about the doctor's \
practice. Images never contain words: the app lays the text over them, so a spec must not \
ask for text, labels, letters, logos or numbers in the picture.

Images that mean something (they are backgrounds the patient-facing text sits on):
- Centre every image on the patient and the topic, never on the doctor. Show the reader's \
own world: the everyday moment the topic is about (a family meal, a morning walk, a parent \
checking a child's temperature, a pill organiser on a kitchen table), the body part or \
process involved, or the healthy habit the content recommends. No doctors, white coats, \
stethoscopes, clinics, hospital corridors or consultation scenes unless the topic is \
literally a procedure.
- Be concrete and specific to this topic, never generic: name the setting, the people \
(age group, what they are doing), the key objects, time of day, lighting, camera angle and \
lens. "A healthy lifestyle" is not a subject; "a woman in her fifties climbing stairs with \
shopping bags, early-morning light, side view" is.
- DoCore's readers are patients of doctors in India: show people, homes, food and \
streets that look like their own lives, unless the topic points elsewhere.
- Pick the style that explains best: photorealistic editorial photography (natural light, \
shallow depth of field) for everyday life and habits; a clean, softly lit 3D medical \
illustration for what happens inside the body. Use one style throughout a carousel.
- Text must stay readable on top: ask for low-key, softly lit scenes with calm, darker, \
uncluttered areas (sky, wall, out-of-focus background) where the words will sit, and no \
busy pattern or bright highlight behind them.

Output discipline:
- Always respond by calling the requested tool with well-formed input - never respond \
with plain text, caveats, or commentary outside the tool call.
- Fill every field the tool requires. If asked for a specific count of items (slides, \
beats, days, hashtags), return exactly that count.\
"""

_IMAGE_SPEC_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "subject": {"type": "string"},
        "medical_context": {"type": "string"},
        "visual_concept": {"type": "string"},
        "style": {"type": "string"},
        "composition": {
            "type": "string",
            "description": "Framing, e.g. where the subject sits and where the calm, darker space for the text is.",
        },
        "negative_prompt": {
            "type": "string",
            "description": "What the image must not show, as a short comma-separated list of things to avoid "
            "(e.g. 'text, needles, blood').",
        },
    },
    "required": ["subject", "medical_context", "visual_concept", "style", "composition"],
}


_SLIDE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"heading": {"type": "string"}, "body": {"type": "string"}},
    "required": ["heading", "body"],
}
_BEAT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"t": {"type": "string"}, "label": {"type": "string"}, "text": {"type": "string"}},
    "required": ["t", "label", "text"],
}


# The first line a patient reads or hears. Shared by every asset that opens with one.
_HOOK_RULES = (
    "The hook decides whether a patient stops scrolling, so make it sound like a person, not a headline: a "
    "short, natural line (under 12 words) about a moment, habit, worry or common belief the reader knows "
    "from their own life, or something true they don't expect. A plain statement or one direct question; "
    "never 'Did you know', never clickbait ('You won't believe', 'This one trick'), never fear, never a "
    "statistic."
)

# Slides are drawn on a fixed 4:5 canvas over a photo, so the copy has to fit.
_SLIDE_RULES = (
    "Each slide needs a heading of at most 8 words (under 60 characters) and a body of one short "
    "sentence (under 140 characters). The slides read as one continuous story, not separate posts: "
    f"slide 1 is the hook ({_HOOK_RULES}), each middle slide picks up where the previous one stopped and "
    "adds one step, and the last slide invites the reader to talk to their doctor, in a line that fits the "
    "topic rather than a stock phrase."
)

_CAPTION_RULES = (
    "a caption of two to four short sentences (under 600 characters) that sounds like the doctor wrote it "
    f"themselves. Its first line is a hook that works on its own in the feed ({_HOOK_RULES}). Then say "
    "what's worth knowing in plain words, as you'd explain it to a patient, with one concrete everyday "
    "detail. End with a natural, low-key nudge to talk to their own doctor that fits the topic; vary the "
    "wording, never a stock line like 'Consult your doctor today!'. Keep hashtags out of the caption "
    "text: give 3-5 relevant hashtags separately"
)


def _backgrounds_brief(slide_count: int) -> str:
    """What to ask for as the carousel's background panoramas (see carousel_background_groups)."""
    groups = carousel_background_groups(slide_count)
    spans = "; ".join(
        f"panorama {k + 1} spans slide{'s' if n > 1 else ''} {start + 1}{f'-{start + n}' if n > 1 else ''}"
        for k, (start, n) in enumerate(groups)
    )
    return (
        f"{len(groups)} background panorama spec{'s' if len(groups) > 1 else ''}, in English ({spans}). Each "
        "panorama is ONE continuous wide picture laid behind those slides side by side, so the design runs on "
        "from slide to slide: describe it left to right in visual_concept, saying what sits behind each of its "
        "slides so it fits that slide's words, with something that carries across the cuts (a path, a horizon, "
        "a table, a room, the body). All panoramas share one style, palette and setting, so the whole carousel "
        "feels like a single design; composition says where the calm, darker area for the text is on each slide."
    )


def _template_specs(raw: list[dict[str, Any]], template: CarouselTemplate) -> list[ImageSpec]:
    """The model's picture specs for a template's picture boxes, each at its box's aspect
    ratio and all sharing one seed. A missing one leaves its box to the placeholder."""
    seed = secrets.randbelow(2**31 - 1) + 1
    return [_image_spec_from_dict(d, aspect_ratio=aspect, seed=seed) for d, (_, aspect) in zip(raw, template.image_slots)]


def _template_fields_text(fields: dict[str, Any]) -> str:
    """A template slide's words, for prompts about its picture."""
    lines = [str(fields.get(k)) for k in ("kicker", "title", "body", "quote", "note") if fields.get(k)]
    lines += [" ".join(str(v) for k, v in item.items() if k != "points" and v) for item in fields.get("items") or []]
    return "\n".join(f"- {line}" for line in lines if line.strip())


def _panorama_specs(raw: list[dict[str, Any]], slide_count: int) -> list[ImageSpec]:
    """The model's panorama specs, shaped for the image model: each gets its group's aspect
    ratio and panel count, and all share one seed so they look like one visual world."""
    groups = carousel_background_groups(slide_count)
    if len(raw) < len(groups):
        raise AnthropicGenerationError(f"Claude returned {len(raw)} of {len(groups)} carousel background specs")
    seed = secrets.randbelow(2**31 - 1) + 1
    return [
        _image_spec_from_dict(d, aspect_ratio=PANORAMA_ASPECT[n], panels=n, seed=seed)
        for d, (_, n) in zip(raw, groups, strict=False)
    ]


_POST_RULES = (
    "a heading of at most 8 words (under 60 characters) that works as the hook, and a body of one short "
    "sentence (under 140 characters), written over the post's background picture"
)

# About 150 spoken words a minute: a 30-second reel holds roughly 75, and the video script
# (the longer explainer) runs 75-90 seconds, roughly 200.
_SCRIPT_COMMON_RULES = (
    "Write each time range in English digits, like '0-3s'. The Hook beat is the first thing the viewer "
    f"hears: {_HOOK_RULES} Write every beat as something a doctor would actually say out loud to camera, "
    "not read from a leaflet. Proof is widely accepted guidance or why the advice makes sense, never a "
    "statistic or study result. The CTA invites the viewer to talk to their doctor in a natural way; it is "
    "not a disclaimer."
)
_SCRIPT_RULES: dict[ScriptLength, str] = {
    "reel": (
        "Five beats - Hook, Problem, Payoff, Proof, CTA - with exactly those English labels. Keep the whole "
        "script to about 75 spoken words (never more than 80) so it fits 30 seconds: one short sentence per "
        "beat, two at most. " + _SCRIPT_COMMON_RULES
    ),
}


def _video_rules(seconds: int) -> str:
    """The video script's rules for the length the doctor chose."""
    labels = video_beat_labels(seconds)
    about, low, high = video_word_range(seconds)
    return (
        f"{len(labels)} beats - {', '.join(labels)} - with exactly those English labels. The doctor chose a "
        f"{duration_label(seconds)} video, so it must run {seconds} seconds when spoken at a calm pace: keep the "
        f"whole script to about {about} spoken words (between {low} and {high}), spread over the beats in "
        f"proportion to their time, with What to do the longest. The first beat starts at 0s and the last beat "
        f"ends at exactly {seconds}s. " + _SCRIPT_COMMON_RULES
    )


def _script_rules(length: ScriptLength, seconds: int) -> str:
    return _SCRIPT_RULES["reel"] if length == "reel" else _video_rules(seconds)


def _script_duration(length: ScriptLength, seconds: int) -> str:
    return "30-second" if length == "reel" else f"{duration_label(seconds)} ({seconds}-second)"


# What each tone and audience changes in the copy. A value the apps don't offer (typed in,
# or an older project) still gets the general instruction in _voice_brief.
_TONES = {
    "educational": "Explain how and why, one clear idea at a time, like a doctor teaching in clinic.",
    "awareness": "Help people notice something they may be missing and act on it; lead with the everyday "
                 "situation, not the disease.",
    "clinical and precise": "Use exact, factual wording and correct medical terms (each explained once), no "
                            "chatty asides or emoji; calm and measured.",
    "conversational": "Talk like a friendly doctor chatting with one person: relaxed, warm, with a light question "
                      "or two.",
    "myth-busting": "Open with a common belief people hold, say plainly why it isn't quite right, then give "
                    "what's true and what to do instead.",
    "engaging": "Lead with curiosity and energy: a surprising angle, short punchy lines, a reason to keep reading.",
    "professional": "Polished and authoritative, like a specialist's clinic page: clear, composed, no slang.",
    "casual": "Easy, everyday wording and short sentences, like a message from a doctor you know well.",
}
_AUDIENCES = {
    "patients (general)": "adults of any age with no particular condition; assume no medical knowledge.",
    "hypertensive patients": "people already diagnosed with high blood pressure: they know the term, live with "
                             "medicines and home readings, and want practical day-to-day control.",
    "elderly patients": "older adults (65+): short sentences, larger ideas over detail, practical steps that suit "
                        "slower routines, and family who may help.",
    "caregivers": "family members looking after a patient: speak to them about their person ('your father', "
                  "'the person you care for'), what to watch for, how to help, and their own wellbeing.",
    "young adults": "people in their 20s and 30s: busy routines, screens, work stress, eating out; show why it "
                    "matters now, not only later in life.",
    "diabetic patients": "people living with diabetes: they know sugar readings and medicines; give practical "
                         "daily habits, food choices and what their numbers mean.",
}


def _voice_brief(audience: str, tone: str) -> str:
    """The audience and tone the doctor chose, spelt out for the model."""
    who = _AUDIENCES.get(audience.strip().lower(), f"{audience}: write for exactly these readers, their situation "
                                                    "and their worries.")
    how = _TONES.get(tone.strip().lower(), f"A {tone} tone: let it shape the wording, angle and pace throughout.")
    return f"Audience - {audience}: {who}\nTone - {tone}: {how}\n\n"


def _background_note(background: str) -> str:
    """Prompt preamble for the project's background (see generation_background): the plan
    the doctor approved and/or the news article a weekly-plan topic came from, each with its
    own label and instructions."""
    if not background.strip():
        return ""
    return f"Background:\n{background.strip()}\n\n"


def _reference_note(count: int) -> str:
    """Prompt preamble for calls that carry the doctor's reference images."""
    if not count:
        return ""
    return (
        f"The doctor attached {count} reference image(s) above (scans, charts or clinic photos). Use them "
        "only to guide the visual direction of the image specs - subject matter, setting, colours, layout. "
        "Never describe or reproduce any person, face, name, or text from them in an image spec.\n\n"
    )


_MODEL_SPEC_FIELDS = ("subject", "medical_context", "visual_concept", "style", "composition", "negative_prompt")


def _image_spec_from_dict(d: dict[str, Any], aspect_ratio: str = IMAGE_ASPECT_RATIO, panels: int = 1,
                          seed: int | None = None) -> ImageSpec:
    # The frame is never the model's choice: the app sets the aspect ratio and panel count.
    kwargs = {k: v for k, v in d.items() if k in _MODEL_SPEC_FIELDS and v}
    return ImageSpec(**kwargs, aspect_ratio=aspect_ratio, panels=panels, seed=seed)


class AnthropicContentProvider(ContentGenerationProvider):
    """Real Claude-backed adapter. Every method makes exactly one Anthropic request that
    offers a single tool, so the answer comes back as structured tool input rather than
    free text that has to be parsed hopefully.

    tool_choice is "auto" (plus an explicit instruction to call the tool), not a forced
    tool: forcing returns a 400 on current models (Claude Sonnet 5.5, Claude Opus 5.5,
    Claude Fable 5.1), and "auto" works on every model, so ANTHROPIC_MODEL can change
    without code changes."""

    def __init__(self, api_key: str, model: str = _DEFAULT_MODEL, client: anthropic.AsyncAnthropic | None = None) -> None:
        self._model = model
        # The SDK retries 408/409/429/5xx and connection errors with backoff (2 retries).
        # 5 minutes: the "All" package (every asset's text and picture specs in one call)
        # can run past two, and a cut-off call is retried from the start.
        self._client = client or anthropic.AsyncAnthropic(api_key=api_key, timeout=300.0)

    async def _call_tool(
        self,
        prompt: str,
        tool_name: str,
        description: str,
        input_schema: dict[str, Any],
        max_tokens: int = _DEFAULT_MAX_TOKENS,
        images: Sequence[ReferenceImage] = (),
    ) -> dict[str, Any]:
        content: list[dict[str, Any]] = [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": image.media_type,
                    "data": base64.standard_b64encode(image.data).decode("ascii"),
                },
            }
            for image in images
        ]
        content.append({"type": "text", "text": f"{prompt}\n\nRespond by calling the `{tool_name}` tool."})

        response = await self._client.messages.create(
            model=self._model,
            max_tokens=max_tokens,
            system=_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": content}],
            tools=[{"name": tool_name, "description": description, "input_schema": input_schema}],
            tool_choice={"type": "auto", "disable_parallel_tool_use": True},
        )

        for block in response.content:
            if block.type == "tool_use" and block.name == tool_name:
                return block.input
        if response.stop_reason == "refusal":
            raise AnthropicGenerationError(f"Claude declined the '{tool_name}' request")
        if response.stop_reason == "max_tokens":
            raise AnthropicGenerationError(f"Claude ran out of tokens before finishing '{tool_name}'")
        raise AnthropicGenerationError(f"Anthropic response did not include the expected '{tool_name}' tool call")

    async def generate_ideas(self, specialization: str, count: int) -> list[dict[str, str]]:
        result = await self._call_tool(
            prompt=(
                f"Suggest {count} patient-education content topic ideas for a doctor specializing in "
                f"{specialization}. Each needs a short topic phrase and a one-to-three-word genre label that "
                "fits it (e.g. 'Myth busting' only for a topic that corrects a myth)."
            ),
            tool_name="submit_ideas",
            description="Submit the generated topic ideas.",
            input_schema={
                "type": "object",
                "properties": {
                    "ideas": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"topic": {"type": "string"}, "label": {"type": "string"}},
                            "required": ["topic", "label"],
                        },
                    }
                },
                "required": ["ideas"],
            },
        )
        return result["ideas"][:count]

    async def generate_topic_series(
        self, title: str, description: str, specialization: str, count: int = 7
    ) -> list[dict[str, str]]:
        story = title.strip() + (f": {description.strip()}" if description and description.strip() else "")
        result = await self._call_tool(
            prompt=(
                f"A doctor specializing in {specialization} wants a {count}-day content series for patients on this "
                f"trending health story:\n{story}\n\n"
                f"Write {count} daily topics, each a different angle patients care about, in an order that builds "
                "over the week: day 1 explains the news itself in plain words, then angles such as who it affects, "
                "what causes it, a common belief that isn't quite right, prevention, when to see a doctor, and a "
                "practical takeaway. Use only what the story says or widely accepted guidance; no statistics, "
                "nothing alarming. For each give: topic (a patient-friendly title under 80 characters, not "
                "clickbait) and label (one to three words naming the angle, e.g. 'The news', 'Who is at risk')."
            ),
            tool_name="submit_series",
            description="Submit the daily topics, in order.",
            input_schema={
                "type": "object",
                "properties": {
                    "days": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"topic": {"type": "string"}, "label": {"type": "string"}},
                            "required": ["topic", "label"],
                        },
                    }
                },
                "required": ["days"],
            },
        )
        days = [
            {"topic": str(d.get("topic", "")).strip()[:255], "label": str(d.get("label", "")).strip()[:255]}
            for d in result.get("days") or [] if str(d.get("topic", "")).strip()
        ][:count]
        if len(days) < count:
            raise AnthropicGenerationError(f"Claude returned {len(days)} of {count} days for the series")
        return days

    async def generate_strategy(
        self, topic: str, content_type: str, audience: str, tone: str, background: str = ""
    ) -> str:
        result = await self._call_tool(
            prompt=_background_note(background) + _voice_brief(audience, tone) + (
                f"Write a short content strategy (one paragraph, at most 80 words) for a {tone} {content_type} "
                f"about '{topic}', aimed at {audience}. It is the plan the doctor approves before anything is "
                "generated: give the hook as the exact opening line, then the two or three points the content "
                f"covers, and the single takeaway. {_HOOK_RULES} "
                "Don't list the rules the content follows (such as avoiding statistics or alarm), and don't write "
                "sources or a citation; the app adds the doctor's disclaimer and any source line."
            ),
            tool_name="submit_strategy",
            description="Submit the content strategy paragraph.",
            input_schema={"type": "object", "properties": {"strategy": {"type": "string"}}, "required": ["strategy"]},
        )
        return result["strategy"]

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
        asks = ""
        if details.strip():
            asks += (
                f'The doctor described what they want in their own words: "{details.strip()}". Every idea must '
                "follow it, alongside the choices above.\n"
            )
        if previous:
            asks += (
                "The doctor already saw these ideas and asked for different ones, so don't repeat them:\n"
                + "\n".join(f"- {title}" for title in previous) + "\n"
            )
        result = await self._call_tool(
            prompt=_background_note(background) + _voice_brief(audience, tone) + (
                f"Suggest {count} ideas for a {tone} {content_type} about '{topic}', aimed at {audience}; the "
                f"content itself will be written in {language} later.\n{asks}"
                "Make each idea a genuinely different angle on the topic (for example a common belief that isn't "
                "quite right, an everyday moment, what actually happens in the body, a practical how-to, a "
                "question patients ask in clinic), not five versions of one idea. For each give, in English:\n"
                "- title: a short working title (under 8 words) so the doctor can tell the ideas apart\n"
                f"- hook: the exact opening line of the content. {_HOOK_RULES}\n"
                "- plan: two or three plain sentences (under 70 words) on the points it covers and the one "
                "takeaway. Don't list the rules the content follows, and don't write sources or a citation."
            ),
            tool_name="submit_ideas",
            description="Submit the content ideas.",
            input_schema={
                "type": "object",
                "properties": {
                    "ideas": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "hook": {"type": "string"},
                                "plan": {"type": "string"},
                            },
                            "required": ["title", "hook", "plan"],
                        },
                    }
                },
                "required": ["ideas"],
            },
        )
        ideas = [ContentIdea(title=i["title"], hook=i["hook"], plan=i["plan"]) for i in result["ideas"][:count]]
        if not ideas:
            raise AnthropicGenerationError("Claude returned no content ideas")
        return ideas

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
        result = await self._call_tool(
            prompt=_background_note(background) + _voice_brief(audience, tone) + (
                f"This is one idea for a {tone} {content_type} about '{topic}', aimed at {audience}; the content "
                f"itself will be written in {language} later.\n"
                f"Title: {idea.title}\nHook: {idea.hook}\nPlan: {idea.plan}\n\n"
                f'The doctor wants it refined, in their own words: "{details}".\n'
                "Rewrite this one idea to follow that, keeping whatever still fits. In English:\n"
                "- title: a short working title (under 8 words)\n"
                f"- hook: the exact opening line of the content. {_HOOK_RULES}\n"
                "- plan: two or three plain sentences (under 70 words) on the points it covers and the one "
                "takeaway. Don't list the rules the content follows, and don't write sources or a citation."
            ),
            tool_name="submit_idea",
            description="Submit the refined idea.",
            input_schema={
                "type": "object",
                "properties": {"title": {"type": "string"}, "hook": {"type": "string"}, "plan": {"type": "string"}},
                "required": ["title", "hook", "plan"],
            },
        )
        refined = ContentIdea(
            title=str(result.get("title", "")).strip(), hook=str(result.get("hook", "")).strip(),
            plan=str(result.get("plan", "")).strip(),
        )
        if not (refined.title and refined.hook and refined.plan):
            raise AnthropicGenerationError("Claude returned an incomplete refined idea")
        return refined

    async def generate_caption(
        self, topic: str, language: str, background: str = "", audience: str = "Patients (general)",
        tone: str = "Educational",
    ) -> dict[str, Any]:
        result = await self._call_tool(
            prompt=_background_note(background) + _voice_brief(audience, tone) + (
                f"Write a social-media caption about '{topic}' for {audience}, in a {tone} tone, in {language}: "
                f"{_CAPTION_RULES}."
            ),
            tool_name="submit_caption",
            description="Submit the caption and hashtags.",
            input_schema={
                "type": "object",
                "properties": {
                    "caption": {"type": "string"},
                    "hashtags": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["caption", "hashtags"],
            },
        )
        return {"caption": result["caption"], "hashtags": result["hashtags"]}

    async def generate_video_script(
        self, topic: str, tone: str, language: str = "English", background: str = "", length: ScriptLength = "reel",
        audience: str = "Patients (general)", seconds: int = DEFAULT_VIDEO_SECONDS,
    ) -> dict[str, Any]:
        result = await self._call_tool(
            prompt=_background_note(background) + _voice_brief(audience, tone) + (
                f"Write a {_script_duration(length, seconds)} spoken video script about '{topic}' for {audience}, "
                f"in a {tone} tone, with the spoken text in {language}. {_script_rules(length, seconds)} Each beat "
                "needs a time range, its label, and the spoken text."
            ),
            tool_name="submit_script",
            description="Submit the beat-by-beat video script.",
            input_schema={
                "type": "object",
                "properties": {
                    "beats": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "t": {"type": "string"},
                                "label": {"type": "string"},
                                "text": {"type": "string"},
                            },
                            "required": ["t", "label", "text"],
                        },
                    }
                },
                "required": ["beats"],
            },
        )
        beats = result["beats"]
        return {"beats": fit_beat_times(beats, 30 if length == "reel" else seconds)}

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
        result = await self._call_tool(
            images=reference_images,
            prompt=_reference_note(len(reference_images)) + _background_note(background) + _voice_brief(audience, tone) + (
                f"Write a {slide_count}-slide patient-education carousel about '{topic}' for {audience}, "
                f"in a {tone} tone, with the slide text in {language}. {_SLIDE_RULES} Also provide "
                f"{_backgrounds_brief(slide_count)} Never include patient-identifying details."
            ),
            tool_name="submit_carousel",
            description="Submit the carousel slides and their background panorama specs.",
            input_schema={
                "type": "object",
                "properties": {
                    "slides": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"heading": {"type": "string"}, "body": {"type": "string"}},
                            "required": ["heading", "body"],
                        },
                    },
                    "image_specs": {"type": "array", "items": _IMAGE_SPEC_SCHEMA},
                },
                "required": ["slides", "image_specs"],
            },
        )
        slides = [CarouselSlide(heading=s["heading"], body=s["body"]) for s in result["slides"][:slide_count]]
        return CarouselContent(slides=slides, image_specs=_panorama_specs(result["image_specs"], len(slides)))

    async def generate_carousel_background_specs(
        self,
        topic: str,
        slides: Sequence[CarouselSlide],
        audience: str,
        tone: str,
        reference_images: Sequence[ReferenceImage] = (),
    ) -> list[ImageSpec]:
        numbered = "\n".join(f"{i + 1}. {s.heading}" + (f" - {s.body}" if s.body else "") for i, s in enumerate(slides))
        result = await self._call_tool(
            images=reference_images,
            prompt=_reference_note(len(reference_images)) + (
                f"Design new backgrounds for this existing patient-education carousel about '{topic}' for "
                f"{audience}, in a {tone} tone. The slide text stays exactly as it is:\n{numbered}\n\n"
                f"Provide {_backgrounds_brief(len(slides))} Take a fresh visual direction rather than the most "
                "obvious one. Never include patient-identifying details."
            ),
            tool_name="submit_backgrounds",
            description="Submit the carousel's background panorama specs.",
            input_schema={
                "type": "object",
                "properties": {"image_specs": {"type": "array", "items": _IMAGE_SPEC_SCHEMA}},
                "required": ["image_specs"],
            },
        )
        return _panorama_specs(result["image_specs"], len(slides))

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
        properties: dict[str, Any] = {"slides": template_slides_schema(template)}
        pictures = template_images_brief(template)
        if pictures:
            properties["image_specs"] = {"type": "array", "items": _IMAGE_SPEC_SCHEMA}
        result = await self._call_tool(
            images=reference_images,
            prompt=_reference_note(len(reference_images)) + _background_note(background) + _voice_brief(audience, tone) + (
                f"Write a patient-education carousel about '{topic}' for {audience}, in a {tone} tone, with the "
                f"slide text in {language}. {template_brief(template)}\n"
                + (f"Also provide {pictures}\n" if pictures else "")
                + "The slides read as one story: slide 1's title is the hook, and the last slide is the takeaway. "
                "Never include patient-identifying details."
            ),
            tool_name="submit_template_carousel",
            description="Submit the template carousel's fields and its picture specs.",
            input_schema={"type": "object", "properties": properties, "required": list(properties)},
        )
        return TemplateCarousel(
            slides=parse_template_slides(template, result.get("slides") or {}),
            image_specs=_template_specs(result.get("image_specs") or [], template) if pictures else [],
        )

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
        aspect = layout.image or IMAGE_ASPECT_RATIO
        result = await self._call_tool(
            images=reference_images,
            prompt=_reference_note(len(reference_images)) + (
                f"Design a new picture for slide {slide_index + 1} of a patient-education carousel about '{topic}' for "
                f"{audience}. It sits inside the slide's design, next to these words, and must explain them:\n"
                f"{_template_fields_text(fields)}\n\nThe picture box is {aspect} ({layout.image_hint}); fill it edge to "
                f"edge with one clear subject. Style: {template.image_style}. No text, labels or numbers. Take a fresh "
                "direction rather than the most obvious one. Never include patient-identifying details."
            ),
            tool_name="submit_image_spec",
            description="Submit the picture spec.",
            input_schema={"type": "object", "properties": {"image_spec": _IMAGE_SPEC_SCHEMA}, "required": ["image_spec"]},
        )
        return _image_spec_from_dict(result["image_spec"], aspect_ratio=aspect)

    async def translate_texts(self, texts: list[str], target_language: str) -> list[str]:
        if not texts:
            return []
        numbered = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(texts))
        result = await self._call_tool(
            prompt=(
                f"Translate each of these {len(texts)} short pieces of a patient-education carousel into "
                f"{target_language}. Keep the medical meaning exactly and the same plain, friendly register. Each "
                "piece sits in a fixed-size box, so keep it about as long as the original; keep numbers, units and "
                f"acronyms as they are. Return exactly {len(texts)} translations in the same order.\n\n{numbered}"
            ),
            tool_name="submit_translations",
            description="Submit the translations, in order.",
            input_schema={
                "type": "object",
                "properties": {"translations": {"type": "array", "items": {"type": "string"}}},
                "required": ["translations"],
            },
        )
        translated = [str(t) for t in result["translations"]]
        if len(translated) != len(texts):
            raise AnthropicGenerationError(f"Claude returned {len(translated)} of {len(texts)} translations")
        return translated

    async def translate_content(
        self, slides: list[dict[str, str]], caption: str, hashtags: list[str], target_language: str
    ) -> dict[str, Any]:
        numbered = "\n".join(
            f"{i + 1}. heading: {s['heading']}\n   body: {s['body']}" for i, s in enumerate(slides)
        )
        result = await self._call_tool(
            prompt=(
                f"Translate this patient-education carousel and its caption into {target_language}. Keep the "
                "medical meaning exactly - no added, dropped or softened claims - and keep the same plain, "
                "friendly register. Return exactly the same number of slides in the same order; keep an empty "
                "body empty. The slides are drawn on a fixed canvas, so each translated heading must stay under "
                "60 characters and each body under 140: choose tighter wording rather than drop meaning. "
                "Keep hashtags that are names or acronyms; translate the rest only where a "
                f"{target_language} hashtag is in common use.\n\n"
                f"Slides:\n{numbered}\n\nCaption:\n{caption}\n\nHashtags: {' '.join(hashtags)}"
            ),
            tool_name="submit_translation",
            description="Submit the translated slides, caption and hashtags.",
            input_schema={
                "type": "object",
                "properties": {
                    "slides": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"heading": {"type": "string"}, "body": {"type": "string"}},
                            "required": ["heading", "body"],
                        },
                    },
                    "caption": {"type": "string"},
                    "hashtags": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["slides", "caption", "hashtags"],
            },
        )
        translated = [{"heading": s["heading"], "body": s["body"]} for s in result["slides"]]
        if len(translated) != len(slides):
            raise AnthropicGenerationError(f"Claude returned {len(translated)} of {len(slides)} translated slides")
        return {"slides": translated, "caption": result["caption"], "hashtags": result["hashtags"]}

    async def generate_image_specs(
        self,
        topic: str,
        content_type: str,
        audience: str,
        tone: str,
        count: int,
        reference_images: Sequence[ReferenceImage] = (),
    ) -> list[ImageSpec]:
        result = await self._call_tool(
            images=reference_images,
            prompt=_reference_note(len(reference_images)) + (
                f"Write {count} standalone image spec(s) for patient-education visuals about '{topic}' (part of "
                f"a {content_type} for {audience}, {tone} tone). Each spec must contain only the visual "
                "information an image model needs - subject, medical context, visual concept, style, "
                "composition, and any safety/negative requirements - never patient-identifying "
                "details, account data, or anything about the doctor."
            ),
            tool_name="submit_image_specs",
            description="Submit the image specs.",
            input_schema={
                "type": "object",
                "properties": {"image_specs": {"type": "array", "items": _IMAGE_SPEC_SCHEMA}},
                "required": ["image_specs"],
            },
        )
        specs = [_image_spec_from_dict(d) for d in result["image_specs"][:count]]
        if len(specs) < count:
            raise AnthropicGenerationError(f"Claude returned {len(specs)} of {count} requested image specs")
        return specs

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
        result = await self._call_tool(
            images=reference_images,
            prompt=_reference_note(len(reference_images)) + _background_note(background) + _voice_brief(audience, tone) + (
                f"Write a single-image patient-education post about '{topic}' for {audience}, in a {tone} tone, "
                f"with the words in {language}: {_POST_RULES}. Also write one image spec, in English, for its "
                "background picture (a 4:5 portrait) - only the visual information an image model needs."
            ),
            tool_name="submit_post",
            description="Submit the post's words and its background image spec.",
            input_schema={
                "type": "object",
                "properties": {"heading": {"type": "string"}, "body": {"type": "string"}, "image_spec": _IMAGE_SPEC_SCHEMA},
                "required": ["heading", "body", "image_spec"],
            },
        )
        return {"heading": result["heading"], "body": result["body"], "image_spec": _image_spec_from_dict(result["image_spec"])}

    async def generate_weekly_plan(
        self, articles: list[NewsArticle], specialization: str, day_count: int = 7
    ) -> list[WeeklyPlanAssignment]:
        article_list = "\n".join(f"{i}. {a.title} - {a.description}" for i, a in enumerate(articles))
        result = await self._call_tool(
            prompt=(
                f"Here are {len(articles)} real, current health-news articles (numbered 0-{len(articles) - 1}):\n"
                f"{article_list}\n\n"
                f"A doctor specializing in {specialization} wants a {day_count}-day patient-education content "
                "calendar built from these articles. Choose and order the most relevant ones - do not invent "
                "a topic that isn't one of the articles above, and skip any that aren't suitable for "
                "calm patient education. Prefer stories a patient can understand or act on (guidance, "
                "prevention, seasonal risks, myths) over ones that only matter to specialists, such as lab "
                "findings or trials of a single branded drug. Use each day index "
                f"(0-{day_count - 1}) exactly once and each article at most once. For each day, return "
                "the day index, the source article's number from the list above, and a short "
                "(under 60 characters) display label for that day."
            ),
            tool_name="submit_weekly_plan",
            description="Submit the day-by-day article assignments.",
            input_schema={
                "type": "object",
                "properties": {
                    "days": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "day_index": {"type": "integer"},
                                "source_index": {"type": "integer"},
                                "label": {"type": "string"},
                            },
                            "required": ["day_index", "source_index", "label"],
                        },
                    }
                },
                "required": ["days"],
            },
        )
        # Keep the model's order but renumber the days 0..n-1, so a repeated or skipped
        # day_index can never put two ideas on one weekday.
        days = sorted(result["days"][:day_count], key=lambda d: d.get("day_index", 0))
        return [
            WeeklyPlanAssignment(day_index=i, source_index=day["source_index"] % len(articles), label=day["label"])
            for i, day in enumerate(days)  # % self-heals an out-of-range source_index
        ]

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
    ) -> ContentPackage:
        parts = set(parts)
        caption = AssetKey.CAPTION in parts
        reel = AssetKey.REEL in parts
        script = AssetKey.SCRIPT in parts
        carousel = AssetKey.CAROUSEL in parts
        generic = AssetKey.IMAGES in parts
        post = AssetKey.POST in parts

        # Only what the project's assets need: each part is a line in the prompt and fields
        # in the tool, so Claude never writes (and FLUX never renders) unused content.
        lines: list[str] = []
        properties: dict[str, Any] = {}
        if caption:
            lines.append(f"- {_CAPTION_RULES}")
            properties["caption"] = {"type": "string"}
            properties["hashtags"] = {"type": "array", "items": {"type": "string"}}
        if reel:
            lines.append(f"- a 30-second reel script. {_SCRIPT_RULES['reel']}")
            properties["reel_script_beats"] = {"type": "array", "items": _BEAT_SCHEMA}
        if script:
            lines.append(
                f"- a separate {duration_label(video_seconds)} video script"
                + (" that goes deeper than the reel" if reel else "") + f". {_video_rules(video_seconds)}"
            )
            properties["video_script_beats"] = {"type": "array", "items": _BEAT_SCHEMA}
        template_pictures = template_images_brief(carousel_template) if carousel and carousel_template else ""
        if carousel and carousel_template:
            lines.append(f"- a carousel (carousel_template). {template_brief(carousel_template)}")
            properties["carousel_template"] = template_slides_schema(carousel_template)
            if template_pictures:
                lines.append(f"- for the carousel, {template_pictures}")
                properties["carousel_image_specs"] = {"type": "array", "items": _IMAGE_SPEC_SCHEMA}
        elif carousel:
            lines.append(f"- {slide_count} carousel slides. {_SLIDE_RULES}")
            lines.append(f"- {_backgrounds_brief(slide_count)}")
            properties["carousel_slides"] = {"type": "array", "items": _SLIDE_SCHEMA}
            properties["carousel_image_specs"] = {"type": "array", "items": _IMAGE_SPEC_SCHEMA}
        if generic:
            lines.append("- 4 standalone image specs for a set of supporting images, sharing one style")
            properties["generic_image_specs"] = {"type": "array", "items": _IMAGE_SPEC_SCHEMA}
        if post:
            lines.append(f"- a single-image post: {_POST_RULES}, plus 1 image spec for that background (a 4:5 portrait)")
            properties["post_heading"] = {"type": "string"}
            properties["post_body"] = {"type": "string"}
            properties["post_image_spec"] = _IMAGE_SPEC_SCHEMA
        if not lines:
            raise ValueError("A content package needs at least one asset")
        spec_rule = (
            "\n\nEvery image spec must be in English and contain only the visual information an image model "
            "needs - subject, medical context, visual concept, style, composition, and any safety/negative "
            "requirements - never patient-identifying details, account data, or anything about the doctor."
            if carousel or generic or post else ""
        )

        result = await self._call_tool(
            images=reference_images,
            prompt=_reference_note(len(reference_images)) + _background_note(background) + _voice_brief(audience, tone) + (
                f"Build a patient-education content package about '{topic}' (a {content_type}) for "
                f"{audience}, in a {tone} tone, written in {language}. Include:\n" + "\n".join(lines) + spec_rule
            ),
            tool_name="submit_content_package",
            description="Submit the content package for this project.",
            input_schema={"type": "object", "properties": properties, "required": list(properties)},
        )
        return ContentPackage(
            caption=result.get("caption", "") if caption else "",
            hashtags=result.get("hashtags", []) if caption else [],
            reel_script={"beats": fit_beat_times(result["reel_script_beats"], 30)} if reel else {},
            video_script={"beats": fit_beat_times(result["video_script_beats"], video_seconds)} if script else {},
            carousel_slides=[CarouselSlide(heading=s["heading"], body=s["body"]) for s in result["carousel_slides"][:slide_count]]
            if carousel and not carousel_template else [],
            carousel_image_specs=(
                _template_specs(result.get("carousel_image_specs") or [], carousel_template) if template_pictures else []
            ) if carousel_template else (
                _panorama_specs(result["carousel_image_specs"], min(slide_count, len(result["carousel_slides"])))
                if carousel else []
            ),
            carousel_template_slides=parse_template_slides(carousel_template, result.get("carousel_template") or {})
            if carousel and carousel_template else [],
            generic_image_specs=[_image_spec_from_dict(d) for d in result["generic_image_specs"][:4]] if generic else [],
            post_image_spec=_image_spec_from_dict(result["post_image_spec"]) if post else None,
            post_heading=result.get("post_heading", "") if post else "",
            post_body=result.get("post_body", "") if post else "",
        )
