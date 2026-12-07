"""The Content Studio: the web app's full editor for a project's carousel and caption.

It is web-only by design - the mobile app keeps its lighter review/edit flow under
/projects. Every route here except /access runs `require_web_client`, so a mobile caller
gets a 403 whose `detail` tells the doctor to sign in on the web (see
app/core/deps.py and the WebOnlyFeatureError handler in app/main.py).

The project's own language lives in its carousel and caption assets; other languages are
ProjectLanguageVariant rows. The design is shared by every language. Saving reopens review
on approved content, exactly like a manual asset edit, so nothing changed ships unreviewed.
"""

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy import select

from app.api.v1.endpoints.projects import (
    BACKGROUND_REGENERATION_CREDITS,
    _caption_footer,
    _get_owned_project,
    _load_reference_images,
    _project_background,
    _with_footer,
    source_line,
)
from app.core.config import settings
from app.services.caption_keywords import keyword_suggestions, without_stock_disclaimer
from app.core.rate_limit import AI_GUARD
from app.core.deps import CurrentDoctor, CurrentPlatform, DbSession, require_web_client, web_only_message
from app.models.doctor import Doctor
from app.models.enums import AssetKey, ContentType, Language, PlanTier, SpendAction
from app.models.project import ContentAsset, ContentProject, ProjectLanguageVariant, ProjectStudioImage
from app.models.settings import DoctorSettings
from app.models.template import Template
from app.schemas.doctor import DoctorProfile
from app.schemas.project import ProjectOut
from app.schemas.settings import DoctorSettingsOut
from app.schemas.studio import (
    MAX_STUDIO_IMAGES,
    BackgroundRegenerateRequest,
    CaptionRegenerateRequest,
    LanguageRequest,
    SlideBackgroundImage,
    StudioBackgroundsOut,
    StudioAccessOut,
    StudioContent,
    StudioDesign,
    StudioImageOut,
    StudioSaveRequest,
    PictureRegenerateRequest,
    StudioPictureOut,
    StudioTemplateOut,
    StudioVariantOut,
    StudioWorkspaceOut,
    TemplateImage,
)
from app.services.carousel_generation import (
    carousel_content,
    slides_content,
    prune_generated_backgrounds,
    render_carousel_backgrounds,
    store_backgrounds,
    store_picture,
)
from app.services.carousel_templates import get_template
from app.services.template_designs import carousel_template_for
from app.services.content_package_pipeline import content_types_label
from app.services.image_uploads import delete_stored_image, safe_filename, store_uploaded_image
from app.services.providers.image_generation.registry import get_image_generation_provider
from app.services.providers.content_generation.registry import get_content_generation_provider
from app.services.approvals import reopen_review
from app.services.brand_colours import doctor_colours, in_brand_colours
from app.services.studio_design import default_design
from app.services.usage_service import plan_allows, require_tier, spend

router = APIRouter(prefix="/studio", tags=["content-studio"])

LANGUAGE_VERSION_CREDITS = 4
CAPTION_REGENERATION_CREDITS = 4
# One new picture for one template slide: a small text call plus one image.
PICTURE_REGENERATION_CREDITS = 1
MAX_STUDIO_IMAGE_BYTES = 5 * 1024 * 1024


@router.get("/access", response_model=StudioAccessOut)
async def studio_access(doctor: CurrentDoctor, platform: CurrentPlatform) -> StudioAccessOut:
    """Safe to call from any client: tells it whether to open the studio or show the
    message instead (what the mobile app should call when the studio entry is tapped)."""
    available = platform == "web"
    return StudioAccessOut(
        available=available,
        platform=platform,
        message=None if available else web_only_message("The Content Studio"),
        web_url=settings.web_app_url,
    )


def _asset(project: ContentProject, key: AssetKey) -> ContentAsset | None:
    return next((a for a in project.assets if a.key == key), None)


def _base_content(project: ContentProject) -> StudioContent | None:
    carousel, caption = _asset(project, AssetKey.CAROUSEL), _asset(project, AssetKey.CAPTION)
    if not (carousel and caption and carousel.content and caption.content):
        return None
    return StudioContent(
        slides=carousel.content.get("slides", []),
        caption=without_stock_disclaimer(caption.content.get("caption", "")),
        hashtags=caption.content.get("hashtags", []),
    )


def _template_category(project: ContentProject) -> ContentType:
    """The studio designs the carousel, so an "All" project uses carousel templates."""
    return ContentType.CAROUSEL if project.content_type == ContentType.ALL else project.content_type


def _variant(project: ContentProject, language: Language) -> ProjectLanguageVariant | None:
    return next((v for v in project.language_variants if v.language == language), None)


def _plan_allows(doctor: Doctor, tier: PlanTier) -> bool:
    return plan_allows(doctor, tier)


async def _load(db: DbSession, doctor: Doctor, project_id: int) -> tuple[ContentProject, DoctorSettings]:
    project = await _get_owned_project(db, doctor.id, project_id)
    prefs = (await db.execute(select(DoctorSettings).where(DoctorSettings.doctor_id == doctor.id))).scalar_one()
    return project, prefs


async def _workspace(db: DbSession, doctor: Doctor, project_id: int) -> StudioWorkspaceOut:
    project, prefs = await _load(db, doctor, project_id)
    content: dict[Language, StudioContent] = {}
    base = _base_content(project)
    if base is not None:
        content[project.language] = base
    for variant in project.language_variants:
        content[variant.language] = StudioContent(
            slides=variant.slides, caption=without_stock_disclaimer(variant.caption.get("caption", "")),
            hashtags=variant.caption.get("hashtags", []),
        )

    layout = project.template_layout
    query = select(Template).where(Template.category == _template_category(project)).order_by(Template.id)
    # A designed template's slides are its layout: it is the only one offered. A plain
    # carousel is offered the plain entries (a designed one needs its own content).
    # An uploaded design, like a designed template, is chosen when the project is created.
    query = query.where(Template.id == project.template_id) if layout or project.template_design else query.where(
        Template.active.is_(True), Template.layout.is_(None), Template.design_pages.is_(None)
    )
    templates = (await db.execute(query)).scalars().all()
    return StudioWorkspaceOut(
        project=ProjectOut.model_validate(project),
        doctor=DoctorProfile.model_validate(doctor),
        settings=DoctorSettingsOut.model_validate(prefs),
        source_line=await source_line(db, project),
        keyword_suggestions=keyword_suggestions(
            doctor.specialization, doctor.clinic_name, doctor.clinic_address, base.hashtags if base else None
        ),
        design=StudioDesign.model_validate(project.design) if project.design else default_design(project, prefs),
        content=content,
        variants=[
            StudioVariantOut(
                language=language,
                is_base=language == project.language,
                exists=language in content,
                locked=language != Language.ENGLISH and not _plan_allows(doctor, PlanTier.PRO),
            )
            for language in Language
        ],
        templates=[
            StudioTemplateOut(
                id=t.id, name=t.name, description=t.description, required_tier=t.required_tier,
                unlocked=_plan_allows(doctor, t.required_tier), layout=t.layout,
            )
            for t in templates
        ],
        template_layout=layout,
        background_images=[StudioImageOut.model_validate(i) for i in project.studio_images],
    )


def _require_assets(project: ContentProject) -> StudioContent:
    base = _base_content(project)
    if base is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Approve the strategy on the project page to generate the carousel first.",
        )
    return base


@router.get("/projects/{project_id}", response_model=StudioWorkspaceOut, dependencies=[Depends(require_web_client)])
async def studio_workspace(project_id: int, doctor: CurrentDoctor, db: DbSession) -> StudioWorkspaceOut:
    return await _workspace(db, doctor, project_id)


@router.put("/projects/{project_id}", response_model=StudioWorkspaceOut, dependencies=[Depends(require_web_client)])
async def save_studio(project_id: int, body: StudioSaveRequest, doctor: CurrentDoctor, db: DbSession) -> StudioWorkspaceOut:
    """"Save to project": one language's slides and caption, plus the shared design and the
    template, all in one transaction. The mobile app sees the result on its next load."""
    project, _ = await _load(db, doctor, project_id)
    _require_assets(project)

    if body.template_id is not None and body.template_id != project.template_id:
        template = await db.get(Template, body.template_id)
        if template is None or template.category != _template_category(project):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found for this project")
        if template.layout or project.template_layout or template.design_pages or project.template_design:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A designed template is chosen when the project is created: its slides are made in that layout.",
            )
        require_tier(doctor, template.required_tier, template.name)
        project.template_id = template.id
    elif "template_id" in body.model_fields_set and body.template_id is None and not project.template_layout:
        # The picker's "No template". A designed template stays: its slides are made in it.
        project.template_id = None

    known_images = {i.id for i in project.studio_images}
    for number, slide in enumerate(body.slides, start=1):
        if slide.background_image and slide.background_image.image_id not in known_images:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Slide {number}'s background image isn't on this project."
            )
        if slide.template and slide.template.image and slide.template.image.image_id not in known_images:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Slide {number}'s picture isn't on this project.")
    sized = await carousel_template_for(db, project)
    if sized and len(body.slides) != len(sized.slides):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"A {sized.name} carousel keeps its {len(sized.slides)} slides.",
        )

    slides = [s.model_dump(exclude_none=True) for s in body.slides]
    # Hashtags aren't shown or posted any more, but the caption model's tags are kept: they
    # are what the studio's keyword suggestions are made from.
    kept = (_asset(project, AssetKey.CAPTION).content or {}) if body.language == project.language else (
        (_variant(project, body.language).caption or {}) if _variant(project, body.language) else {}
    )
    caption = {"caption": body.caption, "hashtags": body.hashtags or kept.get("hashtags", [])}
    if body.language == project.language:
        # New dicts, not in-place edits, so the JSON columns register the change.
        carousel = _asset(project, AssetKey.CAROUSEL)
        carousel.content = carousel_content(carousel.content, slides)
        _asset(project, AssetKey.CAPTION).content = caption
    else:
        variant = _variant(project, body.language)
        if variant is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Create the {body.language.value} version first."
            )
        variant.slides, variant.caption = slides, caption

    project.design = body.design.model_dump()
    await reopen_review(db, project)
    await db.commit()
    return await _workspace(db, doctor, project_id)


def _variant_background(background: str, base: StudioContent, base_language: Language, language: Language) -> str:
    """The project's background plus its carousel as the doctor has it, so the new language
    tells the same story slide for slide, written in that language from the start."""
    numbered = "\n".join(
        f"{i}. {s.heading}" + (f" - {s.body}" if s.body else "") for i, s in enumerate(base.slides, start=1)
    )
    story = (
        f"The carousel already made in {base_language.value}, slide by slide. Write the {language.value} version "
        f"natively in {language.value}, as a doctor would say it to {language.value}-speaking patients (not a "
        "word-for-word translation), keeping the same story and the same point on each slide:\n" + numbered
    )
    return f"{background}\n\n{story}" if background.strip() else story


@router.post("/projects/{project_id}/variants", response_model=StudioWorkspaceOut, dependencies=[Depends(require_web_client), AI_GUARD])
async def create_language_variant(
    project_id: int, body: LanguageRequest, doctor: CurrentDoctor, db: DbSession
) -> StudioWorkspaceOut:
    """Writes the project's carousel and caption in another language (PRO, credits): one
    content-model call, in that language from the start, in the same template with the same
    number of slides. Each slide keeps its background, position, style, moved elements and
    picture from the base slide at its index; only the words are new. Calling it again
    writes that language afresh, replacing any edits made to it."""
    project, _ = await _load(db, doctor, project_id)
    if body.language == project.language:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="That's already the project's language.")
    require_tier(doctor, PlanTier.PRO, "Multilingual output")
    base = _require_assets(project)
    await spend(
        db, doctor, SpendAction.TRANSLATION, credits=LANGUAGE_VERSION_CREDITS, reference=f"project:{project.id}:{body.language.value}"
    )

    template = await carousel_template_for(db, project, len(base.slides))
    package = await get_content_generation_provider().generate_content_package(
        project.topic, content_types_label(project.content_types), project.audience, project.tone, body.language.value,
        slide_count=len(base.slides),
        background=_variant_background(await _project_background(db, project), base, project.language, body.language),
        parts={AssetKey.CAROUSEL, AssetKey.CAPTION}, carousel_template=template, pictures=False,
    )
    written = package.carousel_template_slides if template else slides_content(package.carousel_slides)
    if len(written) < len(base.slides):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"The {body.language.value} version came back with {len(written)} of {len(base.slides)} slides. "
            "Nothing was charged. Please try again.",
        )
    slides = []
    for original, new in zip(base.slides, written):
        slide = {**original.model_dump(exclude_none=True), "heading": new["heading"], "body": new["body"]}
        if isinstance(new.get("template"), dict):
            # The template's picture stays the one on the base slide.
            picture = original.template.image.model_dump() if original.template and original.template.image else None
            slide["template"] = {**new["template"], "image": picture}
        if isinstance(new.get("design"), dict) and original.design is not None:
            # The boxes stay where the doctor has them; only the content boxes' words change.
            words = {b["id"]: b["text"] for b in new["design"]["boxes"] if b.get("role") == "content"}
            slide["design"] = {**original.design.model_dump(), "boxes": [
                {**b.model_dump(), "text": words.get(b.id, b.text)} for b in original.design.boxes
            ]}
        slides.append(slide)
    caption = _with_footer(
        {"caption": package.caption, "hashtags": package.hashtags}, await _caption_footer(db, project, body.language.value)
    )

    variant = _variant(project, body.language)
    if variant is None:
        project.language_variants.append(ProjectLanguageVariant(language=body.language, slides=slides, caption=caption))
    else:
        variant.slides, variant.caption = slides, caption
    await reopen_review(db, project)
    await db.commit()
    return await _workspace(db, doctor, project_id)


@router.post(
    "/projects/{project_id}/caption/regenerate", response_model=StudioWorkspaceOut, dependencies=[Depends(require_web_client), AI_GUARD]
)
async def regenerate_studio_caption(
    project_id: int, body: CaptionRegenerateRequest, doctor: CurrentDoctor, db: DbSession
) -> StudioWorkspaceOut:
    """A fresh AI caption for one language (credits, like Regenerate on the project page),
    with the doctor's disclaimer/citation footer. Hashtags are regenerated too. With the
    doctor's own keywords, the caption is written around them (in English, in any language)
    and they make its keywords line."""
    project, _ = await _load(db, doctor, project_id)
    _require_assets(project)
    variant = None
    if body.language != project.language:
        variant = _variant(project, body.language)
        if variant is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Create the {body.language.value} version first."
            )
    await spend(
        db, doctor, SpendAction.ASSET_REGENERATION, credits=CAPTION_REGENERATION_CREDITS,
        reference=f"project:{project.id}:caption:{body.language.value}",
    )
    caption = await get_content_generation_provider().generate_caption(
        project.topic, body.language.value, background=await _project_background(db, project),
        audience=project.audience, tone=project.tone, keywords=body.keywords or (),
    )
    caption = _with_footer(caption, await _caption_footer(db, project, body.language.value, keywords=body.keywords))
    if variant is None:
        _asset(project, AssetKey.CAPTION).content = caption
    else:
        variant.caption = caption
    await reopen_review(db, project)
    await db.commit()
    return await _workspace(db, doctor, project_id)


def _slides_using(project: ContentProject, image_id: int) -> list[str]:
    """Saved slides with this image as their background or as a designed template's picture,
    e.g. ["English slide 2", "Hindi slide 2"]."""
    carousel = _asset(project, AssetKey.CAROUSEL)
    sources = [(project.language, ((carousel.content if carousel else None) or {}).get("slides", []))]
    sources += [(v.language, v.slides) for v in project.language_variants]
    return [
        f"{language.value} slide {number}"
        for language, slides in sources
        for number, slide in enumerate(slides, start=1)
        if image_id in (
            (slide.get("background_image") or {}).get("image_id"),
            (((slide.get("template") or {}).get("image")) or {}).get("image_id"),
        )
    ]


@router.post(
    "/projects/{project_id}/background-images",
    response_model=StudioWorkspaceOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_web_client)],
)
async def upload_background_image(
    project_id: int, doctor: CurrentDoctor, db: DbSession, file: UploadFile = File(...)
) -> StudioWorkspaceOut:
    """Adds a photo to the project's background library (no credits). Putting it behind a
    slide is a normal design edit, applied by Save to project."""
    project, _ = await _load(db, doctor, project_id)
    _require_assets(project)
    if sum(not i.generated for i in project.studio_images) >= MAX_STUDIO_IMAGES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"A project can hold up to {MAX_STUDIO_IMAGES} background images. Remove one first.",
        )
    stored = await store_uploaded_image(file, f"studio-backgrounds/{doctor.id}/{project.id}", MAX_STUDIO_IMAGE_BYTES, "5MB")
    project.studio_images.append(
        ProjectStudioImage(
            doctor_id=doctor.id,
            storage_key=stored.key,
            content_type=stored.content_type,
            size_bytes=stored.size_bytes,
            original_filename=safe_filename(file.filename),
        )
    )
    await db.commit()
    return await _workspace(db, doctor, project_id)


@router.delete(
    "/projects/{project_id}/background-images/{image_id}",
    response_model=StudioWorkspaceOut,
    dependencies=[Depends(require_web_client)],
)
async def delete_background_image(project_id: int, image_id: int, doctor: CurrentDoctor, db: DbSession) -> StudioWorkspaceOut:
    """Removes a photo from the library. Refused while a saved slide still uses it, so
    approved content never loses its background behind the doctor's back."""
    project, _ = await _load(db, doctor, project_id)
    image = next((i for i in project.studio_images if i.id == image_id), None)
    if image is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Background image not found on this project")
    if used := _slides_using(project, image_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This image is the background of {', '.join(used)}. Remove it from those slides and save first.",
        )
    storage_key = image.storage_key
    project.studio_images.remove(image)
    await db.commit()
    await delete_stored_image(storage_key, f"studio-backgrounds/{doctor.id}/")
    return await _workspace(db, doctor, project_id)


@router.post(
    "/projects/{project_id}/backgrounds/regenerate",
    response_model=StudioBackgroundsOut,
    dependencies=[Depends(require_web_client), AI_GUARD],
)
async def regenerate_backgrounds(
    project_id: int, body: BackgroundRegenerateRequest, doctor: CurrentDoctor, db: DbSession
) -> StudioBackgroundsOut:
    """New AI backgrounds for the slides being edited (credits and one image, like the
    project page's carousel choice). They join the library and come back laid out per slide
    for the editor to show; Save to project applies them, so unsaved edits are never lost.

    Older AI backgrounds that no saved slide and no slide of this draft uses are cleared
    first, so regenerating again and again doesn't pile up unused pictures."""
    project, _ = await _load(db, doctor, project_id)
    _require_assets(project)
    carousel = _asset(project, AssetKey.CAROUSEL)
    await spend(
        db, doctor, SpendAction.ASSET_REGENERATION, credits=BACKGROUND_REGENERATION_CREDITS, images=1,
        reference=f"asset:{carousel.id}:backgrounds:{body.language.value}",
    )
    stale = prune_generated_backgrounds(project, keep=_draft_image_ids(body.slides))
    rendered = await render_carousel_backgrounds(
        get_content_generation_provider(),
        in_brand_colours(get_image_generation_provider(), await doctor_colours(db, doctor.id)), project,
        [{"heading": s.heading, "body": s.body} for s in body.slides],
        reference_images=await _load_reference_images(project),
    )
    layout = await store_backgrounds(db, project, rendered, len(body.slides))
    await db.commit()
    for key in stale:
        await delete_stored_image(key, f"studio-backgrounds/{doctor.id}/")
    return StudioBackgroundsOut(
        workspace=await _workspace(db, doctor, project_id),
        slide_backgrounds=[SlideBackgroundImage.model_validate(b) for b in layout if b is not None],
    )


def _draft_image_ids(slides) -> set[int]:
    """Every studio image an unsaved draft shows: backgrounds and template pictures."""
    ids = {s.background_image.image_id for s in slides if s.background_image}
    return ids | {s.template.image.image_id for s in slides if s.template and s.template.image}


@router.post(
    "/projects/{project_id}/pictures/regenerate",
    response_model=StudioPictureOut,
    dependencies=[Depends(require_web_client), AI_GUARD],
)
async def regenerate_picture(
    project_id: int, body: PictureRegenerateRequest, doctor: CurrentDoctor, db: DbSession
) -> StudioPictureOut:
    """"Regenerate image" on one slide of a designed template: a new picture for that
    slide's picture box only (not a background), made for its current words and the topic,
    at the box's shape and in the template's style. One credit and one image. It joins the
    library and comes back for the editor to show; Save to project applies it. Every other
    picture stays as it is."""
    project, _ = await _load(db, doctor, project_id)
    _require_assets(project)
    template = get_template(project.template_layout, len(body.slides))
    if template is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only a designed template's slides have pictures.")
    if body.slide_index >= len(body.slides) or body.slide_index >= len(template.slides) or not template.slides[body.slide_index].image:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="That slide has no picture to regenerate.")
    slide = body.slides[body.slide_index]
    carousel = _asset(project, AssetKey.CAROUSEL)
    await spend(
        db, doctor, SpendAction.ASSET_REGENERATION, credits=PICTURE_REGENERATION_CREDITS, images=1,
        reference=f"asset:{carousel.id}:picture:{body.slide_index}",
    )
    stale = prune_generated_backgrounds(project, keep=_draft_image_ids(body.slides))
    spec = await get_content_generation_provider().generate_template_image_spec(
        project.topic, template, body.slide_index, (slide.template.model_dump() if slide.template else {"title": slide.heading}),
        project.audience, reference_images=await _load_reference_images(project),
    )
    images = in_brand_colours(get_image_generation_provider(), await doctor_colours(db, doctor.id))
    [image] = await images.render_images([spec])
    row = await store_picture(db, project, image)
    await db.commit()
    for key in stale:
        await delete_stored_image(key, f"studio-backgrounds/{doctor.id}/")
    return StudioPictureOut(workspace=await _workspace(db, doctor, project_id), image=TemplateImage(image_id=row.id))
