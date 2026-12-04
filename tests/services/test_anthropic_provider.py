import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import anthropic
import httpx2
import pytest

from app.models.enums import AssetKey
from app.services.providers.common import CarouselSlide, NewsArticle, ReferenceImage, doctor_brief, generation_background
from app.services.providers.content_generation.anthropic_provider import (
    AnthropicContentProvider,
    AnthropicGenerationError,
)

_PACKAGE_INPUT = {
    "strategy": "A clear, friendly explainer.",
    "caption": "Here's what to know.",
    "hashtags": ["#Health"],
    "reel_script_beats": [{"t": "0-3s", "label": "Hook", "text": "Did you know..."}],
    "video_script_beats": [{"t": "0-6s", "label": "Hook", "text": "Here is the longer story..."}],
    "carousel_slides": [{"heading": "Intro", "body": "Overview."}],
    "carousel_image_specs": [
        {"subject": "Intro", "medical_context": "BP", "visual_concept": "overview", "style": "flat", "composition": "centered"}
    ],
    "generic_image_specs": [
        {"subject": "Support", "medical_context": "BP", "visual_concept": "support", "style": "flat", "composition": "centered"}
    ],
    "post_image_spec": {
        "subject": "Post",
        "medical_context": "BP",
        "visual_concept": "summary",
        "style": "flat",
        "composition": "centered",
    },
}


def _system_text(kwargs) -> str:
    """The system prompt's text: it is sent as cached text blocks."""
    return "".join(block["text"] for block in kwargs["system"])


def _tool_response(tool_name: str, tool_input: dict, stop_reason: str = "tool_use"):
    block = SimpleNamespace(type="tool_use", name=tool_name, input=tool_input)
    return SimpleNamespace(content=[block], stop_reason=stop_reason)


def _fake_client(response) -> MagicMock:
    client = MagicMock()
    client.messages.create = AsyncMock(return_value=response)
    return client


@pytest.mark.asyncio
async def test_generate_caption_sends_one_request_and_parses_tool_input():
    client = _fake_client(_tool_response("submit_caption", {"caption": "Know your numbers.", "hashtags": ["#Heart"]}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", model="claude-sonnet-5-5", client=client)

    result = await provider.generate_caption("Blood pressure basics", "English")

    assert client.messages.create.await_count == 1
    kwargs = client.messages.create.await_args.kwargs
    assert kwargs["model"] == "claude-sonnet-5-5"
    # Forced tool_choice 400s on current models - the adapter must ask, not force.
    assert kwargs["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    assert [t["name"] for t in kwargs["tools"]] == ["submit_caption"]
    assert "submit_caption" in kwargs["messages"][0]["content"][-1]["text"]
    assert result == {"caption": "Know your numbers.", "hashtags": ["#Heart"]}


@pytest.mark.asyncio
async def test_generate_weekly_plan_self_heals_out_of_range_source_index():
    articles = [NewsArticle(title=f"Article {i}", description="d", source="s", url="u", published_at="p") for i in range(3)]
    client = _fake_client(
        _tool_response("submit_weekly_plan", {"days": [{"day_index": 0, "source_index": 99, "label": "Day one"}]})
    )
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    assignments = await provider.generate_weekly_plan(articles, "Cardiology", day_count=1)

    assert len(assignments) == 1
    assert 0 <= assignments[0].source_index < len(articles)


@pytest.mark.asyncio
async def test_generate_content_package_maps_full_response_into_dataclass():
    client = _fake_client(_tool_response("submit_content_package", _PACKAGE_INPUT))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    package = await provider.generate_content_package(
        topic="Blood pressure basics", content_type="Carousel", audience="Patients", tone="Educational", language="English", slide_count=1
    )

    assert client.messages.create.await_count == 1  # exactly one Claude call for the whole package
    assert package.caption == "Here's what to know."
    assert package.carousel_slides[0].heading == "Intro"
    assert package.carousel_image_specs[0].subject == "Intro"
    assert package.post_image_spec.subject == "Post"
    # No reference images -> text only, no image blocks.
    assert [b["type"] for b in client.messages.create.await_args.kwargs["messages"][0]["content"]] == ["text"]


@pytest.mark.asyncio
async def test_generate_content_package_sends_reference_images_before_the_text():
    client = _fake_client(_tool_response("submit_content_package", _PACKAGE_INPUT))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)
    images = [ReferenceImage(media_type="image/png", data=b"png-bytes"), ReferenceImage(media_type="image/jpeg", data=b"jpg")]

    await provider.generate_content_package(
        topic="Blood pressure basics", content_type="Carousel", audience="Patients", tone="Educational",
        language="English", slide_count=1, reference_images=images,
    )

    content = client.messages.create.await_args.kwargs["messages"][0]["content"]
    assert [b["type"] for b in content] == ["image", "image", "text"]
    assert content[0]["source"] == {
        "type": "base64", "media_type": "image/png", "data": base64.standard_b64encode(b"png-bytes").decode(),
    }
    assert content[1]["source"]["media_type"] == "image/jpeg"
    assert "2 reference image(s)" in content[2]["text"]


_SPEC = {"subject": "Heart", "medical_context": "BP", "visual_concept": "chart", "style": "flat", "composition": "centered"}


@pytest.mark.asyncio
async def test_generate_image_specs_sends_references_and_returns_exactly_count():
    client = _fake_client(_tool_response("submit_image_specs", {"image_specs": [_SPEC, _SPEC, _SPEC]}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    specs = await provider.generate_image_specs(
        "BP basics", "Carousel", "Patients", "Educational", 2,
        reference_images=[ReferenceImage(media_type="image/png", data=b"png")],
    )

    assert [s.subject for s in specs] == ["Heart", "Heart"]  # trimmed to the requested count
    content = client.messages.create.await_args.kwargs["messages"][0]["content"]
    assert [b["type"] for b in content] == ["image", "text"]
    assert "1 reference image(s)" in content[-1]["text"]


@pytest.mark.asyncio
async def test_generate_image_specs_rejects_a_short_reply():
    client = _fake_client(_tool_response("submit_image_specs", {"image_specs": [_SPEC]}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    with pytest.raises(AnthropicGenerationError, match="1 of 4"):
        await provider.generate_image_specs("BP basics", "Carousel", "Patients", "Educational", 4)


@pytest.mark.asyncio
async def test_generate_carousel_content_sends_reference_images():
    client = _fake_client(
        _tool_response("submit_carousel", {"slides": [{"heading": "H", "body": "B"}], "image_specs": [_SPEC]})
    )
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    carousel = await provider.generate_carousel_content(
        "BP basics", "Carousel", "Patients", "Educational", slide_count=1,
        reference_images=[ReferenceImage(media_type="image/webp", data=b"w")],
    )

    assert carousel.slides[0].heading == "H"
    content = client.messages.create.await_args.kwargs["messages"][0]["content"]
    assert content[0]["source"]["media_type"] == "image/webp"


@pytest.mark.asyncio
async def test_every_call_sends_the_shared_system_prompt():
    client = _fake_client(_tool_response("submit_caption", {"caption": "x", "hashtags": []}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    await provider.generate_caption("Blood pressure basics", "English")

    system = _system_text(client.messages.create.await_args.kwargs)
    assert len(system) > 100
    assert "patient" in system.lower()
    assert "never" in system.lower()  # safety constraints are present, not just a role blurb


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stop_reason", "match"),
    [("end_turn", "did not include the expected 'submit_caption'"), ("refusal", "declined"), ("max_tokens", "ran out of tokens")],
)
async def test_missing_tool_call_raises_a_clear_error(stop_reason: str, match: str):
    response = SimpleNamespace(content=[SimpleNamespace(type="text", text="No tool for you.")], stop_reason=stop_reason)
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=_fake_client(response))

    with pytest.raises(AnthropicGenerationError, match=match):
        await provider.generate_caption("topic", "English")


@pytest.mark.asyncio
async def test_real_sdk_request_is_well_formed_on_the_wire():
    """Runs the real SDK end to end against a mock transport (no network), so a request
    the SDK or API would reject - bad image block, unknown parameter - fails here."""
    captured: dict = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx2.Response(
            200,
            json={
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-5-5",
                "content": [{"type": "tool_use", "id": "toolu_1", "name": "submit_content_package", "input": _PACKAGE_INPUT}],
                "stop_reason": "tool_use",
                "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 10},
            },
        )

    sdk_client = anthropic.AsyncAnthropic(
        api_key="sk-ant-test",
        base_url="https://api.anthropic.test",
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
        max_retries=0,
    )
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=sdk_client)

    package = await provider.generate_content_package(
        topic="Blood pressure basics", content_type="Carousel", audience="Patients", tone="Educational",
        language="English", slide_count=1, reference_images=[ReferenceImage(media_type="image/webp", data=b"webp")],
    )

    assert captured["url"] == "https://api.anthropic.test/v1/messages"
    assert captured["headers"]["x-api-key"] == "sk-ant-test"
    body = captured["body"]
    assert body["model"] == "claude-sonnet-5-5"
    assert body["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    assert body["messages"][0]["content"][0]["source"]["media_type"] == "image/webp"
    assert package.post_image_spec.subject == "Post"


@pytest.mark.asyncio
async def test_generate_weekly_plan_renumbers_repeated_day_indexes():
    articles = [NewsArticle(title=f"A{i}", description="d", source="s", url=f"https://x/{i}", published_at="") for i in range(3)]
    client = _fake_client(
        _tool_response("submit_weekly_plan", {"days": [
            {"day_index": 1, "source_index": 2, "label": "Second"},
            {"day_index": 0, "source_index": 0, "label": "First"},
            {"day_index": 1, "source_index": 1, "label": "Third"},
        ]})
    )
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    assignments = await provider.generate_weekly_plan(articles, "Cardiology", day_count=3)

    assert [(a.day_index, a.label) for a in assignments] == [(0, "First"), (1, "Second"), (2, "Third")]


def test_every_image_spec_is_4_5_portrait_whatever_the_model_says():
    from app.services.providers.content_generation.anthropic_provider import _IMAGE_SPEC_SCHEMA, _image_spec_from_dict

    assert "aspect_ratio" not in _IMAGE_SPEC_SCHEMA["properties"]
    spec = _image_spec_from_dict({"subject": "s", "medical_context": "m", "visual_concept": "v", "style": "st",
                                  "composition": "c", "aspect_ratio": "16:9"})
    assert spec.aspect_ratio == "4:5"


@pytest.mark.asyncio
async def test_script_prompt_carries_language_word_limit_and_background():
    beats = [{"t": "0-3s", "label": "Hook", "text": "नमस्ते"}]
    client = _fake_client(_tool_response("submit_script", {"beats": beats}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    await provider.generate_video_script(
        "Dengue", "Educational", language="Hindi",
        background=generation_background(article="Dengue cases rise: A summary. (The Hindu)", plan="Lead with the monsoon."),
    )

    kwargs = client.messages.create.await_args_list[0].kwargs  # [1] is the Hindi proofread
    prompt = kwargs["messages"][0]["content"][-1]["text"]
    assert "spoken text in Hindi" in prompt and "about 130 spoken words" in prompt
    assert prompt.startswith("Background:\n<background>The content plan the doctor approved.")
    assert "in your own words:\nLead with the monsoon." in prompt
    assert "The news article this topic came from." in prompt and "Dengue cases rise" in prompt
    assert "don't quote its numbers" in prompt
    assert "Don't write a disclaimer" in _system_text(kwargs)


@pytest.mark.asyncio
async def test_carousel_prompt_carries_the_language():
    client = _fake_client(_tool_response("submit_carousel", {"slides": [{"heading": "h", "body": "b"}], "image_specs": [{"subject": "s", "medical_context": "m", "visual_concept": "v", "style": "st", "composition": "c"}]}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)
    await provider.generate_carousel_content("Dengue", "Carousel", "Patients", "Educational", 1, language="Marathi")
    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert "slide text in Marathi" in prompt and "Background" not in prompt
    assert "under 60 characters" in prompt and "under 140" in prompt


@pytest.mark.asyncio
async def test_carousel_backgrounds_are_panoramas_spread_across_the_slides():
    slides = [{"heading": f"h{i}", "body": "b"} for i in range(5)]
    client = _fake_client(_tool_response("submit_carousel", {"slides": slides, "image_specs": [{"subject": "s", "medical_context": "m", "visual_concept": "v", "style": "st", "composition": "c"}, {"subject": "s", "medical_context": "m", "visual_concept": "v", "style": "st", "composition": "c"}, {"subject": "s", "medical_context": "m", "visual_concept": "v", "style": "st", "composition": "c"}]}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)
    carousel = await provider.generate_carousel_content("Dengue", "Carousel", "Patients", "Educational", 5)

    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert "panorama 1 spans slides 1-3; panorama 2 spans slides 4-5" in prompt
    assert "one continuous story" in prompt
    # The app sets each panorama's frame (never the model), and one seed ties them together.
    assert [(s.panels, s.aspect_ratio) for s in carousel.image_specs] == [(3, "21:9"), (2, "3:2")]
    assert len({s.seed for s in carousel.image_specs}) == 1
    system = _system_text(client.messages.create.await_args.kwargs)
    assert "never on the doctor" in system and "No doctors, white coats" in system


@pytest.mark.asyncio
async def test_too_few_carousel_backgrounds_is_an_error():
    slides = [{"heading": "h", "body": "b"}] * 4
    client = _fake_client(_tool_response("submit_carousel", {"slides": slides, "image_specs": []}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)
    with pytest.raises(AnthropicGenerationError, match="0 of 1 carousel background"):
        await provider.generate_carousel_content("Dengue", "Carousel", "Patients", "Educational", 4)


@pytest.mark.asyncio
async def test_video_script_prompt_asks_for_the_longer_script():
    beats = [{"t": "0-6s", "label": "Hook", "text": "Hello"}]
    client = _fake_client(_tool_response("submit_script", {"beats": beats}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    await provider.generate_video_script("Dengue", "Educational", length="video")

    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    # No length chosen: the default 90 seconds, about 200 words, seven beats.
    assert "1 min 30 s (90-second) spoken video script" in prompt and "about 198 spoken words" in prompt
    assert "7 beats" in prompt and "ends at exactly 90s" in prompt and "about 75 spoken words" not in prompt


@pytest.mark.asyncio
async def test_package_asks_for_a_short_reel_and_a_separate_longer_video_script():
    client = _fake_client(_tool_response("submit_content_package", _PACKAGE_INPUT))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    package = await provider.generate_content_package(
        topic="BP", content_type="All", audience="Patients", tone="Educational", language="English",
        slide_count=1, parts={AssetKey.REEL, AssetKey.SCRIPT},
    )

    kwargs = client.messages.create.await_args.kwargs
    prompt = kwargs["messages"][0]["content"][-1]["text"]
    assert "reel script of at most 60 seconds" in prompt and "about 130 spoken words (never more than 140)" in prompt
    assert "separate 1 min 30 s video script that goes deeper than the reel" in prompt and "about 198 spoken words" in prompt
    tool = kwargs["tools"][0]["input_schema"]
    assert set(tool["required"]) == {"reel_script_beats", "video_script_beats"}
    assert package.reel_script["beats"][0]["text"] == "Did you know..."
    assert package.video_script["beats"][0]["text"] == "Here is the longer story..."


@pytest.mark.asyncio
async def test_reel_only_package_asks_for_no_video_script():
    client = _fake_client(_tool_response("submit_content_package", _PACKAGE_INPUT))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    package = await provider.generate_content_package(
        topic="BP", content_type="Reel content", audience="Patients", tone="Educational", language="English",
        parts={AssetKey.REEL},
    )

    tool = client.messages.create.await_args.kwargs["tools"][0]["input_schema"]
    assert tool["required"] == ["reel_script_beats"]
    assert package.video_script == {} and package.reel_script["beats"]


@pytest.mark.asyncio
async def test_background_specs_keep_the_slide_text_and_cover_every_slide():
    spec = {"subject": "s", "medical_context": "m", "visual_concept": "v", "style": "st", "composition": "c"}
    client = _fake_client(_tool_response("submit_backgrounds", {"image_specs": [spec, spec]}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)
    slides = [CarouselSlide(heading=f"Slide {i}", body="Body" if i else "") for i in range(5)]

    specs = await provider.generate_carousel_background_specs("BP", slides, "Patients", "Educational")

    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert "1. Slide 0\n2. Slide 1 - Body" in prompt and "The slide text stays exactly as it is" in prompt
    assert [(s.panels, s.aspect_ratio) for s in specs] == [(3, "21:9"), (2, "3:2")]
    assert specs[0].seed == specs[1].seed


@pytest.mark.asyncio
async def test_content_ideas_carry_the_choices_and_the_refine_description():
    ideas = [{"title": f"Idea {i}", "hook": "Your chai has more sugar than you think.", "plan": "Plan."} for i in range(6)]
    client = _fake_client(_tool_response("submit_ideas", {"ideas": ideas}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    result = await provider.generate_content_ideas(
        "Diabetes", "Carousel", "Adults 40+", "Reassuring", language="Hindi", count=5,
        details="Focus on festival sweets", previous=["Old idea A", "Old idea B"],
    )

    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert "Suggest 5 ideas for a Reassuring Carousel about 'Diabetes', aimed at Adults 40+" in prompt
    assert "content will be written in Hindi" in prompt and "written natively in Hindi" in prompt
    assert "In English" not in prompt and "later" not in prompt
    assert "<doctor_input>Focus on festival sweets</doctor_input>" in prompt and "Every idea must follow it" in prompt
    assert "- <doctor_input>Old idea A</doctor_input>\n- <doctor_input>Old idea B</doctor_input>" in prompt and "don't repeat them" in prompt
    assert "never 'Did you know'" in prompt  # the hook rules
    assert [i.title for i in result] == [f"Idea {i}" for i in range(5)]  # exactly the count asked for


@pytest.mark.asyncio
async def test_first_round_of_ideas_has_no_refine_lines():
    client = _fake_client(_tool_response("submit_ideas", {"ideas": [{"title": "t", "hook": "h", "plan": "p"}]}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)
    await provider.generate_content_ideas("BP", "Reel", "Patients", "Educational")
    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert "described what they want" not in prompt and "already saw" not in prompt


@pytest.mark.asyncio
async def test_no_ideas_is_an_error():
    client = _fake_client(_tool_response("submit_ideas", {"ideas": []}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)
    with pytest.raises(AnthropicGenerationError, match="no content ideas"):
        await provider.generate_content_ideas("BP", "Reel", "Patients", "Educational")


@pytest.mark.asyncio
async def test_captions_hooks_and_scripts_ask_for_a_human_voice():
    client = _fake_client(_tool_response("submit_caption", {"caption": "c", "hashtags": []}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)
    await provider.generate_caption("BP", "English")
    kwargs = client.messages.create.await_args.kwargs
    prompt = kwargs["messages"][0]["content"][-1]["text"]
    assert "sounds like the doctor wrote it" in prompt and "first line is a hook" in prompt
    assert "never a stock line like 'Consult your doctor today!'" in prompt
    system = _system_text(kwargs)
    assert "Sounding human" in system and '"Did you know"' in system and "No em dashes" in system

    client = _fake_client(_tool_response("submit_content_package", _PACKAGE_INPUT))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)
    await provider.generate_content_package("BP", "All", "Patients", "Educational", "English")
    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert "sounds like the doctor wrote it" in prompt  # the package caption
    assert "slide 1 is the hook (The hook decides whether a patient stops scrolling" in prompt
    assert "The Hook beat is the first thing the viewer hears" in prompt
    assert "a heading of at most 8 words (under 60 characters) that works as the hook" in prompt  # the post


def _template_answer(template):
    from app.services.carousel_templates import TEMPLATES  # noqa: F401

    slides = {}
    for i, layout in enumerate(template.slides):
        fields = {t.name: f"{t.name} {i}" for t in layout.fields}
        for lst in layout.lists:
            fields[lst.name] = [f"{lst.name} {k}" for k in range(lst.count)]
        if layout.items:
            fields["items"] = [{t.name: f"{t.name} {k}" for t in layout.items.fields} for k in range(layout.items.count + 2)]
        slides[f"slide_{i + 1}"] = fields
    spec = {"subject": "s", "medical_context": "m", "visual_concept": "v", "style": "st", "composition": "c"}
    return slides, [spec] * len(template.image_slots)


@pytest.mark.asyncio
async def test_a_template_carousel_asks_for_its_fields_and_pictures_at_their_box_shape():
    from app.services.carousel_templates import TEMPLATES

    template = TEMPLATES["vitals"]
    slides, specs = _template_answer(template)
    client = _fake_client(_tool_response("submit_template_carousel", {"slides": slides, "image_specs": specs}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    made = await provider.generate_template_carousel("Vital signs", template, "Adults", "Calm", language="Hindi")

    kwargs = client.messages.create.await_args.kwargs
    prompt = kwargs["messages"][0]["content"][-1]["text"]
    assert 'the "Vital Signs" template: exactly 4 slides' in prompt and "slide text in Hindi" in prompt
    assert "picture 2 for slide 2" in prompt and template.image_style in prompt
    schema = kwargs["tools"][0]["input_schema"]
    assert list(schema["properties"]["slides"]["properties"]) == ["slide_1", "slide_2", "slide_3", "slide_4"]
    assert [s.aspect_ratio for s in made.image_specs] == ["1:1", "3:4"]
    assert made.image_specs[0].seed == made.image_specs[1].seed
    assert [len(s["template"]["items"]) for s in made.slides] == [3, 4, 4, 4]  # extras cut to the layout's count
    assert made.slides[0]["heading"] == "title 0"


@pytest.mark.asyncio
async def test_the_package_fills_the_template_instead_of_plain_slides():
    from app.services.carousel_templates import TEMPLATES

    template = TEMPLATES["warm"]
    slides, specs = _template_answer(template)
    answer = {**_PACKAGE_INPUT, "carousel_template": slides, "carousel_image_specs": specs}
    client = _fake_client(_tool_response("submit_content_package", answer))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    package = await provider.generate_content_package(
        "Anaemia", "Carousel", "Adults", "Warm", "English", parts={AssetKey.CAROUSEL, AssetKey.CAPTION}, carousel_template=template,
    )

    properties = client.messages.create.await_args.kwargs["tools"][0]["input_schema"]["properties"]
    assert "carousel_template" in properties and "carousel_slides" not in properties
    assert package.carousel_slides == [] and len(package.carousel_template_slides) == 4
    assert [s.aspect_ratio for s in package.carousel_image_specs] == ["1:1"]


@pytest.mark.asyncio
async def test_one_slides_new_picture_fits_its_words_and_box():
    from app.services.carousel_templates import TEMPLATES

    spec = {"subject": "s", "medical_context": "m", "visual_concept": "v", "style": "st", "composition": "c"}
    client = _fake_client(_tool_response("submit_image_spec", {"image_spec": spec}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    made = await provider.generate_template_image_spec(
        "Flu", TEMPLATES["guide"], 0, {"title": "Flu season", "body": "Simple steps", "items": []}, "Adults",
    )

    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert "- Flu season\n- Simple steps" in prompt and "The picture box is 16:9" in prompt
    assert made.aspect_ratio == "16:9"


@pytest.mark.asyncio
async def test_a_trend_series_asks_for_seven_angles_on_the_story():
    days = [{"topic": f"Topic {i}", "label": f"Angle {i}"} for i in range(8)]
    client = _fake_client(_tool_response("submit_series", {"days": days}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    series = await provider.generate_topic_series("Heart attacks in under-40s", "A review of cardiac registries.", "Cardiology")

    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert "7-day patient-education series" in prompt and "Heart attacks in under-40s: A review of cardiac registries." in prompt
    assert "medical topic, never news" in prompt and "explains the news" not in prompt and "no statistics" in prompt
    assert [d["topic"] for d in series] == [f"Topic {i}" for i in range(7)]


@pytest.mark.asyncio
async def test_topic_lists_are_written_natively_in_the_doctors_language():
    days = [{"topic": f"Topic {i}", "label": f"Angle {i}"} for i in range(7)]
    client = _fake_client(_tool_response("submit_series", {"days": days}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    await provider.generate_topic_series("Dengue after the monsoon", "", "General medicine", language="Marathi")
    marathi = client.messages.create.await_args_list[0].kwargs["messages"][0]["content"][-1]["text"]
    await provider.generate_topic_series("Dengue after the monsoon", "", "General medicine")
    english = client.messages.create.await_args_list[-1].kwargs["messages"][0]["content"][-1]["text"]

    assert "natively in Marathi" in marathi and "not translated from English" in marathi
    assert "natively in" not in english


@pytest.mark.asyncio
async def test_a_short_series_is_an_error():
    client = _fake_client(_tool_response("submit_series", {"days": [{"topic": "Only one", "label": "x"}]}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)
    with pytest.raises(AnthropicGenerationError, match="1 of 7 days"):
        await provider.generate_topic_series("Story", "", "Cardiology")


@pytest.mark.asyncio
async def test_refining_one_idea_sends_that_idea_and_the_description():
    from app.services.providers.common import ContentIdea

    client = _fake_client(_tool_response("submit_idea", {"title": "New title", "hook": "New hook.", "plan": "New plan."}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    refined = await provider.refine_content_idea(
        "BP", "Carousel", "Adults", "Calm", ContentIdea(title="Old title", hook="Old hook.", plan="Old plan."), "For new patients",
    )

    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert "Title: Old title\nHook: Old hook.\nPlan: Old plan." in prompt and '"For new patients"' in prompt
    assert "Rewrite this one idea" in prompt and "never 'Did you know'" in prompt
    assert (refined.title, refined.hook, refined.plan) == ("New title", "New hook.", "New plan.")


@pytest.mark.asyncio
async def test_the_video_script_runs_as_long_as_the_doctor_chose():
    beats = [{"t": "0-10s", "label": "Hook", "text": "Hello"}, {"t": "10-170s", "label": "CTA", "text": "Bye"}]
    client = _fake_client(_tool_response("submit_script", {"beats": beats}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    script = await provider.generate_video_script("Dengue", "Educational", length="video", seconds=180)

    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert "3 min (180-second) spoken video script" in prompt and "about 396 spoken words" in prompt
    assert "9 beats" in prompt and "Common mistake" in prompt and "ends at exactly 180s" in prompt
    # The model's timings are stretched so the script ends exactly at the chosen length.
    assert [b["t"] for b in script["beats"]] == ["0-11s", "11-180s"]


@pytest.mark.asyncio
async def test_the_package_script_follows_the_chosen_length():
    client = _fake_client(_tool_response("submit_content_package", _PACKAGE_INPUT))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    package = await provider.generate_content_package(
        topic="BP", content_type="Video script", audience="Caregivers", tone="Myth-busting", language="English",
        parts={AssetKey.SCRIPT, AssetKey.CAPTION}, video_seconds=45,
    )

    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert "separate 45 s video script." in prompt and "5 beats" in prompt and "about 99 spoken words" in prompt
    assert package.video_script["beats"][-1]["t"] == "0-45s"


@pytest.mark.asyncio
async def test_every_prompt_spells_out_the_audience_and_tone():
    script = _fake_client(_tool_response("submit_script", {"beats": [{"t": "0-30s", "label": "Hook", "text": "Hi"}]}))
    caption = _fake_client(_tool_response("submit_caption", {"caption": "Hi", "hashtags": ["#BP"]}))
    package = _fake_client(_tool_response("submit_content_package", _PACKAGE_INPUT))

    await AnthropicContentProvider(api_key="k", client=caption).generate_caption(
        "BP", "English", audience="Caregivers", tone="Myth-busting"
    )
    await AnthropicContentProvider(api_key="k", client=script).generate_video_script(
        "BP", "Clinical and precise", audience="Elderly patients"
    )
    await AnthropicContentProvider(api_key="k", client=package).generate_content_package(
        topic="BP", content_type="Carousel", audience="Young adults", tone="Conversational", language="English",
        slide_count=1, parts={AssetKey.CAROUSEL},
    )

    def prompt(client):
        return client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]

    assert "Audience - <doctor_input>Caregivers</doctor_input>: family members looking after a patient" in prompt(caption)
    assert "Tone - <doctor_input>Myth-busting</doctor_input>: Open with a common belief" in prompt(caption)
    assert "for Caregivers, in a Myth-busting tone" in prompt(caption)
    assert "Audience - <doctor_input>Elderly patients</doctor_input>: older adults" in prompt(script)
    assert "Tone - <doctor_input>Clinical and precise</doctor_input>: Use exact, factual wording" in prompt(script)
    assert "Audience - <doctor_input>Young adults</doctor_input>" in prompt(package) and "Tone - <doctor_input>Conversational</doctor_input>" in prompt(package)
    assert "must read clearly differently" in _system_text(package.messages.create.await_args.kwargs)


@pytest.mark.asyncio
async def test_an_audience_or_tone_the_apps_dont_list_still_steers_the_copy():
    client = _fake_client(_tool_response("submit_caption", {"caption": "Hi", "hashtags": ["#BP"]}))
    await AnthropicContentProvider(api_key="k", client=client).generate_caption(
        "BP", "English", audience="New mothers", tone="Reassuring"
    )
    text = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert "Audience - <doctor_input>New mothers</doctor_input>: <doctor_input>New mothers</doctor_input>: write for exactly these readers" in text
    assert "Tone - <doctor_input>Reassuring</doctor_input>: A <doctor_input>Reassuring</doctor_input> tone: let it shape" in text


@pytest.mark.asyncio
async def test_a_reel_is_fitted_to_one_minute_at_most():
    beats = [{"t": "0-5s", "label": "Hook", "text": "a"}, {"t": "5-30s", "label": "CTA", "text": "b"}]
    client = _fake_client(_tool_response("submit_script", {"beats": beats}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    script = await provider.generate_video_script("BP", "Educational", length="reel")

    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert "60-second (at most)" in prompt and "about 130 spoken words (never more than 140)" in prompt
    assert [b["t"] for b in script["beats"]] == ["0-10s", "10-60s"]


@pytest.mark.asyncio
async def test_the_strategy_is_written_in_the_chosen_language():
    client = _fake_client(_tool_response("submit_strategy", {"strategy": "योजना"}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)
    assert await provider.generate_strategy("BP", "Carousel", "Patients", "Educational", language="Hindi") == "योजना"
    prompt = client.messages.create.await_args_list[0].kwargs["messages"][0]["content"][-1]["text"]
    assert "aimed at Patients, in Hindi" in prompt


@pytest.mark.asyncio
async def test_the_doctors_practice_and_place_reach_the_prompt_but_not_by_name():
    client = _fake_client(_tool_response("submit_caption", {"caption": "Hi", "hashtags": ["#BP"]}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)
    doctor = doctor_brief(
        "Cardiology", "Heart failure", "MD", "Heart Care Clinic", "12 MG Road, Kothrud, Pune 411038", "Mostly over 60",
    )

    await provider.generate_caption("BP", "English", background=generation_background(plan="Plan.", doctor=doctor))

    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert "Practice: Cardiology, Heart failure (MD)" in prompt
    assert "Clinic: Heart Care Clinic, Kothrud, Pune" in prompt and "411038" not in prompt and "MG Road" not in prompt
    assert "Patients they mostly see: Mostly over 60" in prompt
    assert "don't name the doctor, the clinic or its address" in prompt
    assert prompt.index("The doctor this content goes out under") < prompt.index("The content plan the doctor approved")


@pytest.mark.asyncio
async def test_a_words_only_package_asks_for_no_pictures():
    reply = {"carousel_slides": [{"heading": "h", "body": "b"}], "caption": "c", "hashtags": ["#BP"]}
    client = _fake_client(_tool_response("submit_content_package", reply))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    package = await provider.generate_content_package(
        topic="BP", content_type="Carousel", audience="Patients", tone="Educational", language="Hindi",
        slide_count=1, parts={AssetKey.CAROUSEL, AssetKey.CAPTION}, pictures=False,
    )

    kwargs = client.messages.create.await_args.kwargs
    assert set(kwargs["tools"][0]["input_schema"]["required"]) == {"carousel_slides", "caption", "hashtags"}
    assert "panorama" not in kwargs["messages"][0]["content"][-1]["text"]
    assert package.carousel_slides[0].heading == "h" and package.carousel_image_specs == []


@pytest.mark.asyncio
async def test_a_weekly_plan_day_gets_a_medical_topic_not_the_headline():
    articles = [NewsArticle(title="Dengue cases surge in Mumbai", description="d", source="s", url="u", published_at="p")]
    client = _fake_client(_tool_response("submit_weekly_plan", {"days": [
        {"day_index": 0, "source_index": 0, "topic": "Dengue: warning signs that need a doctor", "label": "Dengue"},
    ]}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    [day] = await provider.generate_weekly_plan(articles, "General medicine", day_count=1)

    kwargs = client.messages.create.await_args.kwargs
    assert "topic" in kwargs["tools"][0]["input_schema"]["properties"]["days"]["items"]["required"]
    assert "must not read like news" in kwargs["messages"][0]["content"][-1]["text"]
    assert day.topic == "Dengue: warning signs that need a doctor" and day.source_index == 0


def _two_step_client(first, second) -> MagicMock:
    client = MagicMock()
    client.messages.create = AsyncMock(side_effect=[first, second])
    return client


@pytest.mark.asyncio
async def test_hindi_copy_is_proofread_by_a_second_request():
    draft = {"caption": "आपका बीपी रोज नापे", "hashtags": ["#स्वास्थ्य"]}
    client = _two_step_client(
        _tool_response("submit_caption", draft),
        _tool_response("submit_proofread", {"lines": ["अपना बीपी रोज़ नापें।"]}),
    )
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    result = await provider.generate_caption("BP", "Hindi")

    assert client.messages.create.await_count == 2
    proofread = client.messages.create.await_args.kwargs
    assert [t["name"] for t in proofread["tools"]] == ["submit_proofread"]
    sent = proofread["messages"][0]["content"][-1]["text"]
    assert "Hindi copy editor" in sent and '["आपका बीपी रोज नापे"]' in sent and "#स्वास्थ्य" not in sent
    assert result == {"caption": "अपना बीपी रोज़ नापें।", "hashtags": ["#स्वास्थ्य"]}


@pytest.mark.asyncio
async def test_a_proofread_that_loses_lines_keeps_the_first_draft():
    beats = [{"t": "0-5s", "label": "Hook", "text": "तुमचा ताप"}, {"t": "5-10s", "label": "CTA", "text": "डॉक्टरांना भेटा"}]
    client = _two_step_client(
        _tool_response("submit_script", {"beats": beats}),
        _tool_response("submit_proofread", {"lines": ["फक्त एक ओळ"]}),
    )
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    result = await provider.generate_video_script("Fever", "Educational", language="Marathi")

    assert [b["text"] for b in result["beats"]] == ["तुमचा ताप", "डॉक्टरांना भेटा"]


@pytest.mark.asyncio
async def test_a_failed_proofread_keeps_the_first_draft():
    client = _two_step_client(
        _tool_response("submit_caption", {"caption": "तुमचा ताप", "hashtags": []}),
        _tool_response("something_else", {}),
    )
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    assert (await provider.generate_caption("Fever", "Marathi"))["caption"] == "तुमचा ताप"


@pytest.mark.asyncio
async def test_english_copy_and_image_specs_are_never_proofread():
    package = {**_PACKAGE_INPUT, "carousel_image_specs": [{**_PACKAGE_INPUT["carousel_image_specs"][0], "subject": "ताप"}]}
    client = _fake_client(_tool_response("submit_content_package", package))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)
    await provider.generate_content_package(
        topic="BP", content_type="Carousel", audience="Patients", tone="Educational", language="Hindi",
        slide_count=1, parts={AssetKey.CAROUSEL},
    )
    # The only Devanagari is inside an image spec, which stays as the image model's English brief.
    assert client.messages.create.await_count == 1

    client = _fake_client(_tool_response("submit_caption", {"caption": "Know your numbers.", "hashtags": ["#BP"]}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)
    await provider.generate_caption("BP", "English")
    assert client.messages.create.await_count == 1


@pytest.mark.asyncio
async def test_caption_works_the_doctors_keywords_in_and_keeps_them_english():
    client = _fake_client(_tool_response("submit_caption", {"caption": "x", "hashtags": []}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    await provider.generate_caption("Blood pressure basics", "English", keywords=["Cardiologist in Pune", "Heart clinic Baner"])
    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert "<doctor_input>Cardiologist in Pune</doctor_input>; <doctor_input>Heart clinic Baner</doctor_input>" in prompt
    assert "reads naturally" in prompt and "never a list of keywords" in prompt
    assert "don't translate" not in prompt  # an English caption needs no such note

    await provider.generate_caption("Blood pressure basics", "Marathi", keywords=["Cardiologist in Pune"])
    prompt = client.messages.create.await_args_list[1].kwargs["messages"][0]["content"][-1]["text"]
    assert "in English and in Latin letters, inside the Marathi sentences" in prompt


@pytest.mark.asyncio
async def test_caption_without_keywords_has_no_keyword_note():
    client = _fake_client(_tool_response("submit_caption", {"caption": "x", "hashtags": []}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)
    await provider.generate_caption("Blood pressure basics", "English")
    assert "searching for these phrases" not in client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]


@pytest.mark.asyncio
async def test_system_prompt_is_cached_for_an_hour_and_unchanged():
    from app.services.providers.content_generation.anthropic_provider import _SYSTEM_PROMPT

    client = _fake_client(_tool_response("submit_ideas", {"ideas": [{"topic": f"Topic {i}", "label": "Heart"} for i in range(3)]}))
    provider = AnthropicContentProvider(api_key="test", client=client)
    await provider.generate_ideas("Cardiology", 3)

    system = client.messages.create.await_args.kwargs["system"]
    assert len(system) == 1
    assert system[0]["text"] == _SYSTEM_PROMPT  # the same text as before, only cached
    assert system[0]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}


@pytest.mark.asyncio
async def test_one_idea_at_a_time_asks_for_a_new_angle():
    client = _fake_client(_tool_response("submit_ideas", {"ideas": [{"title": "Next", "hook": "h", "plan": "p"}]}))
    provider = AnthropicContentProvider(api_key="sk-ant-test", client=client)

    ideas = await provider.generate_content_ideas(
        "Diabetes", "Carousel", "Adults 40+", "Reassuring", count=1, previous=["Sweet tea habits"]
    )

    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"][-1]["text"]
    assert len(ideas) == 1
    assert "Suggest 1 idea for a Reassuring Carousel" in prompt
    assert "different from every idea listed above" in prompt and "Sweet tea habits" in prompt
    assert "Take this angle on the topic: a common belief that isn't quite right" in prompt  # idea 2's angle
    assert "versions of one idea" not in prompt
