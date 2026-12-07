import hashlib
import json
import logging

from fastapi import APIRouter, File, HTTPException, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.deps import CurrentDoctor, DbSession
from app.core.features import content_type_offered
from app.core.exceptions import PlanUpgradeRequiredError, QuotaExceededError
from app.models.enums import (
    AssetKey,
    AssetStatus,
    ContentType,
    ExportDestination,
    Language,
    PlanTier,
    ProjectStatus,
    SpendAction,
)
from app.models.doctor import Doctor
from app.models.project import ContentAsset, ContentProject, ProjectReferenceImage
from app.models.settings import DoctorSettings
from app.models.template import Template
from app.models.weekly_plan import WeeklyPlan, WeeklyPlanDay
from app.schemas.project import (
    AssetContentUpdate,
    CarouselBackgroundRequest,
    ContentIdeaOut,
    ExportRequest,
    MarkReviewedRequest,
    ProjectCreate,
    ProjectDraftSave,
    IdeaRefinedOut,
    IdeaRefineRequest,
    ProjectIdeasOut,
    ProjectIdeasRequest,
    ProjectListOut,
    ProjectOut,
    ProjectUpdate,
)
from app.services.approvals import reopen_review, void_pending
from app.services.caption_keywords import is_stock_disclaimer, keywords_line, location_keywords
from app.services.content_language import remember_language
from app.core.rate_limit import AI_GUARD
from app.schemas.asset_content import validate_asset_content
from app.services.image_uploads import delete_stored_image, safe_filename, store_uploaded_image
from app.services.providers.common import (
    DEFAULT_CAROUSEL_SLIDES,
    DEFAULT_VIDEO_SECONDS,
    EXPANDED_REEL_SECONDS,
    MAX_VIDEO_SECONDS,
    REEL_SECONDS,
    fit_beat_times,
    script_seconds,
    seconds_for_words,
    spoken_words,
    words_for_seconds,
    ContentIdea,
    ReferenceImage,
    doctor_brief,
    generation_background,
)
from app.services.providers.content_generation.base import ContentGenerationProvider
from app.services.providers.content_generation.registry import get_content_generation_provider
from app.services.providers.image_generation.base import ImageGenerationProvider
from app.services.providers.image_generation.registry import get_image_generation_provider
from app.schemas.studio import StudioDesign, TemplateBackground
from app.services.carousel_generation import (
    attach_backgrounds,
    build_carousel_draft,
    carousel_content,
    prune_generated_backgrounds,
    render_carousel_backgrounds,
    saved_backgrounds,
    store_backgrounds,
    with_backgrounds,
)
from app.services.content_package_pipeline import assets_for_types, content_types_label, generate_project_content
from app.services.providers.social_publish.registry import get_social_publish_provider
from app.services.providers.storage.registry import get_storage_provider
from app.services.template_designs import carousel_template_for, placeholder_pages
from app.services.brand_colours import doctor_colours, in_brand_colours
from app.services.studio_design import brand_background, default_design
from app.services import admin_events
from app.services.usage_service import require_tier, spend

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/projects", tags=["projects"])

# Per-asset regeneration: the standalone image set's size, which assets read the project's
# reference images, and the images each regeneration renders (for the usage quota).
_IMAGE_SET_SIZE = 4
_VISUAL_ASSET_KEYS = {AssetKey.CAROUSEL, AssetKey.IMAGES, AssetKey.POST}
_IMAGES_PER_REGENERATION = {AssetKey.IMAGES: 1, AssetKey.POST: 1, AssetKey.CAROUSEL: 1}

MAX_REFERENCE_IMAGES = 5
# Images are sent to the content model base64-encoded, and the API caps each image at
# 5MB; 3.75MB of raw bytes stays under that once encoded (base64 adds a third).
MAX_REFERENCE_IMAGE_BYTES = int(3.75 * 1024 * 1024)

# New backgrounds behind unchanged slide text: a small text call plus one image batch.
BACKGROUND_REGENERATION_CREDITS = 2
APPROVAL_CREDITS = 3
# Namespace for the per-project advisory lock held while its content is generated.
_GENERATION_LOCK = 7303



async def _get_owned_project(db: DbSession, doctor_id: int, project_id: int) -> ContentProject:
    result = await db.execute(
        select(ContentProject)
        .options(
            selectinload(ContentProject.assets),
            selectinload(ContentProject.reference_images),
            selectinload(ContentProject.language_variants),
            selectinload(ContentProject.studio_images),
        )
        .where(ContentProject.id == project_id, ContentProject.doctor_id == doctor_id)
    )
    project = result.scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    admin_events.attribute(project_id=project.id)
    return project


async def _check_choices(
    db: DbSession, doctor: CurrentDoctor, body: ProjectCreate | ProjectIdeasRequest
) -> WeeklyPlanDay | None:
    """The create page's plan checks (language, template), shared by the ideas step and
    project creation so a choice above the plan is caught before any idea is written.
    Returns the weekly-plan day the topic came from, if it is still free."""
    if body.language != Language.ENGLISH:
        try:
            require_tier(doctor, PlanTier.PRO, "Multilingual output")
        except PlanUpgradeRequiredError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.message) from exc

    if body.template_id is not None:
        result = await db.execute(select(Template).where(Template.id == body.template_id))
        template = result.scalar_one_or_none()
        if template is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
        if not template.active or not content_type_offered(template.category):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{template.name} is no longer offered.")
        if (template.layout or template.design_pages) and not {ContentType.CAROUSEL, ContentType.ALL} & set(body.content_types):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{template.name} is a carousel template: include Carousel (or All) in the content.",
            )
        try:
            require_tier(doctor, template.required_tier, template.name)
        except PlanUpgradeRequiredError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.message) from exc

    if body.weekly_plan_day_id is None:
        return None
    return await db.scalar(
        select(WeeklyPlanDay)
        .join(WeeklyPlan)
        .where(
            WeeklyPlanDay.id == body.weekly_plan_day_id,
            WeeklyPlanDay.project_id.is_(None),
            WeeklyPlan.doctor_id == doctor.id,
        )
    )


def _strategy_from_idea(idea: ContentIdeaOut) -> str:
    return f'{idea.title.strip()}\n\nHook: "{idea.hook.strip()}"\n\n{idea.plan.strip()}'


@router.post("/ideas", response_model=ProjectIdeasOut, dependencies=[AI_GUARD])
async def suggest_project_ideas(body: ProjectIdeasRequest, doctor: CurrentDoctor, db: DbSession) -> ProjectIdeasOut:
    """The create page's "Generate ideas": up to five different ideas (title, hook, plan) for
    the chosen topic and options, before any project exists. The web app asks for one at a
    time (`count=1`), passing the titles already shown so each new one takes another angle.
    With `details` (Refine) the ideas follow the doctor's own description too. Free, like the
    strategy it replaces."""
    day = await _check_choices(db, doctor, body)
    ideas = await get_content_generation_provider().generate_content_ideas(
        body.topic.strip(), content_types_label(body.content_types), body.audience, body.tone, language=body.language.value,
        count=body.count, details=body.details, previous=body.previous,
        background=generation_background(article=_day_background(day), doctor=_doctor_brief(doctor)),
    )
    await remember_language(db, doctor.id, body.language)  # the next create page starts on it
    await db.commit()
    return ProjectIdeasOut(ideas=[ContentIdeaOut(title=i.title, hook=i.hook, plan=i.plan) for i in ideas])


@router.post("/ideas/refine", response_model=IdeaRefinedOut, dependencies=[AI_GUARD])
async def refine_project_idea(body: IdeaRefineRequest, doctor: CurrentDoctor, db: DbSession) -> IdeaRefinedOut:
    """Refine on one idea: that idea rewritten to follow the doctor's description, keeping
    the choices on the page. The other ideas stay as they are. One small call; free, like
    the ideas themselves."""
    day = await _check_choices(db, doctor, body)
    refined = await get_content_generation_provider().refine_content_idea(
        body.topic.strip(), content_types_label(body.content_types), body.audience, body.tone,
        ContentIdea(title=body.idea.title, hook=body.idea.hook, plan=body.idea.plan), body.details.strip(),
        language=body.language.value,
        background=generation_background(article=_day_background(day), doctor=_doctor_brief(doctor)),
    )
    return IdeaRefinedOut(idea=ContentIdeaOut(title=refined.title, hook=refined.hook, plan=refined.plan))


def _draft_name(topic: str) -> str:
    topic = " ".join(topic.split())
    return (topic[:77] + "...") if len(topic) > 80 else (topic or "Untitled draft")


def _apply_draft(project: ContentProject, body: ProjectDraftSave) -> None:
    types = list(dict.fromkeys(body.content_types)) or [ContentType.CAROUSEL]
    project.name = _draft_name(body.topic)
    project.topic = body.topic.strip()[:500]
    project.content_type = types[0] if len(types) == 1 else ContentType.ALL
    project.chosen_content_types = [t.value for t in types] if len(types) > 1 else None
    project.language, project.audience, project.tone = body.language, body.audience, body.tone
    project.draft_state = {"step": body.step, **body.state}


async def _get_owned_draft(db: DbSession, doctor_id: int, project_id: int) -> ContentProject:
    project = await db.scalar(
        select(ContentProject).where(ContentProject.id == project_id, ContentProject.doctor_id == doctor_id)
    )
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found")
    admin_events.attribute(project_id=project.id)
    if project.draft_state is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This project has already been created.")
    return project


@router.post("/drafts", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def save_new_draft(body: ProjectDraftSave, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    """Starts saving the create page as the doctor fills it in: a Draft project holding the
    page as they left it (see ContentProject.draft_state). Free; nothing is generated."""
    project = ContentProject(doctor_id=doctor.id, status=ProjectStatus.DRAFT)
    _apply_draft(project, body)
    db.add(project)
    await db.commit()
    return await _project_out(db, doctor.id, project.id)


@router.put("/drafts/{project_id}", response_model=ProjectOut)
async def save_draft(project_id: int, body: ProjectDraftSave, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    """Saves the create page again (the latest state replaces the last). 409 once the
    project has been made from it."""
    project = await _get_owned_draft(db, doctor.id, project_id)
    _apply_draft(project, body)
    await db.commit()
    return await _project_out(db, doctor.id, project.id)


async def _slide_count(db: DbSession, body: ProjectCreate) -> int | None:
    """The carousel's slide count as chosen (else the default); None without a carousel. A
    designed template without a chosen count keeps its own slides (None)."""
    if AssetKey.CAROUSEL not in assets_for_types(body.content_types):
        return None
    if body.template_id is not None and body.slide_count is None:
        template = await db.get(Template, body.template_id)
        # An uploaded design with placeholders has a slide per page, like a designed template.
        if template is not None and (template.layout or placeholder_pages(template) is not None):
            return None
    return body.slide_count or DEFAULT_CAROUSEL_SLIDES


@router.post("", response_model=ProjectOut, status_code=status.HTTP_201_CREATED, dependencies=[AI_GUARD])
async def create_project(body: ProjectCreate, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    """Makes the project. With `draft_id`, the draft saved from the create page becomes it."""
    draft = await _get_owned_draft(db, doctor.id, body.draft_id) if body.draft_id is not None else None
    day = await _check_choices(db, doctor, body)
    if body.idea is not None:
        strategy_text = _strategy_from_idea(body.idea)
    else:
        strategy_text = await get_content_generation_provider().generate_strategy(
            body.topic, content_types_label(body.content_types), body.audience, body.tone,
            background=generation_background(article=_day_background(day), doctor=_doctor_brief(doctor)),
            language=body.language.value,
        )

    fields = dict(
        name=body.name,
        topic=body.topic,
        content_type=body.content_type,
        chosen_content_types=[t.value for t in body.content_types] if len(body.content_types) > 1 else None,
        language=body.language,
        audience=body.audience,
        tone=body.tone,
        video_seconds=body.video_seconds if AssetKey.SCRIPT in assets_for_types(body.content_types) else None,
        slide_count=await _slide_count(db, body),
        template_id=body.template_id,
        weekly_plan_day_id=day.id if day is not None else None,  # only a day of this doctor's plan
        strategy_text=strategy_text,
    )
    if draft is None:
        project = ContentProject(doctor_id=doctor.id, **fields)
        db.add(project)
    else:
        project = draft
        for field, value in fields.items():
            setattr(project, field, value)
        project.draft_state = None
    await db.flush()

    if day is not None:
        day.project_id = project.id
    await remember_language(db, doctor.id, body.language)

    await db.commit()
    return await _project_out(db, doctor.id, project.id)


@router.get("", response_model=list[ProjectListOut])
async def list_projects(doctor: CurrentDoctor, db: DbSession, status_filter: ProjectStatus | None = None) -> list[ProjectListOut]:
    query = (
        select(ContentProject)
        .options(selectinload(ContentProject.assets))
        .where(ContentProject.doctor_id == doctor.id)
        .order_by(ContentProject.updated_at.desc())
    )
    if status_filter is not None:
        query = query.where(ContentProject.status == status_filter)
    result = await db.execute(query)
    return [ProjectListOut.model_validate(p) for p in result.scalars().all()]


@router.get("/{project_id}", response_model=ProjectOut)
async def get_project(project_id: int, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    project = await _get_owned_project(db, doctor.id, project_id)
    return ProjectOut.model_validate(project)


@router.patch("/{project_id}", response_model=ProjectOut)
async def update_project(project_id: int, body: ProjectUpdate, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    project = await _get_owned_project(db, doctor.id, project_id)

    if body.template_id is not None and body.template_id != project.template_id:
        result = await db.execute(select(Template).where(Template.id == body.template_id))
        template = result.scalar_one_or_none()
        if template is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
        try:
            require_tier(doctor, template.required_tier, template.name)
        except PlanUpgradeRequiredError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.message) from exc
        project.template_id = body.template_id

    if body.name is not None:
        project.name = body.name

    await db.commit()
    return await _project_out(db, doctor.id, project.id)


@router.post("/{project_id}/strategy/approve", response_model=ProjectOut, dependencies=[AI_GUARD])
async def approve_strategy(project_id: int, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    """Approves the strategy and generates every asset. The charge, the approval and the
    content are one transaction: if generation fails, nothing is saved or charged and the
    project can simply be approved again (never left half-made, "generating" forever)."""
    # One generation per project at a time: a second click waits here, then sees it done.
    await db.execute(select(func.pg_advisory_xact_lock(_GENERATION_LOCK, project_id)))
    project = await _get_owned_project(db, doctor.id, project_id)
    if project.strategy_approved:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Strategy already approved")

    try:
        await spend(db, doctor, SpendAction.STRATEGY_APPROVAL, credits=12, images=4, reference=f"project:{project_id}")
    except (QuotaExceededError, PlanUpgradeRequiredError) as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=exc.message) from exc

    project.strategy_approved = True
    project.status = ProjectStatus.GENERATING
    # Only the content type's own assets (all six for "All").
    for key in assets_for_types(project.content_types):
        # Append through the relationship (not db.add with a bare project_id) so the
        # already-loaded `project.assets` collection stays in sync - this session has
        # expire_on_commit=False, so a bare db.add() here would leave the in-memory
        # collection stale (empty) for the rest of this request, even though the row is
        # correctly persisted. _project_out's re-query below would then hand the caller
        # an empty `assets: []` right after approval despite the DB having 6 rows.
        project.assets.append(ContentAsset(key=key, status=AssetStatus.GENERATING))
    await db.flush()

    stale = await _generate_all_assets(db, project)
    project.status = ProjectStatus.IN_REVIEW
    await db.commit()
    await _delete_stored(stale, doctor.id)
    return await _project_out(db, doctor.id, project.id)


@router.post("/{project_id}/regenerate", response_model=ProjectOut, dependencies=[AI_GUARD])
async def regenerate_all_assets(project_id: int, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    """Regenerates every asset of the project in one go (the project page's "All" tab),
    with the same single content-model call as the first generation. Reopens the review.
    Switched off while settings.regenerate_all_enabled is false: the web app regenerates one
    asset at a time."""
    if not settings.regenerate_all_enabled:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Regenerate all is no longer offered. Regenerate each asset on its own instead.",
        )
    project = await _get_owned_project(db, doctor.id, project_id)
    if not project.strategy_approved or not project.assets:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Approve the strategy to generate content first.")
    try:
        await spend(db, doctor, SpendAction.ASSET_REGENERATION, credits=12, images=4, reference=f"project:{project_id}:all")
    except (QuotaExceededError, PlanUpgradeRequiredError) as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=exc.message) from exc

    for asset in project.assets:
        asset.status = AssetStatus.GENERATING
    await reopen_review(db, project)
    await db.flush()
    stale = await _generate_all_assets(db, project)
    project.status = ProjectStatus.IN_REVIEW
    project.reviewed = False
    await db.commit()
    await _delete_stored(stale, doctor.id)
    return await _project_out(db, doctor.id, project.id)


async def _delete_stored(keys: list[str], doctor_id: int) -> None:
    for key in keys:
        await delete_stored_image(key, f"studio-backgrounds/{doctor_id}/")


async def _generate_all_assets(db: DbSession, project: ContentProject) -> list[str]:
    """Bulk generation of all the project's assets: exactly one content-model call
    (generate_project_content -> generate_content_package) and one parallel image batch.
    Per-asset regeneration (regenerate_asset/_fill_asset below) stays call-by-call, so
    regenerating one asset never regenerates the others.

    Returns the storage keys of AI backgrounds the new carousel replaced, for the caller to
    delete once committed."""
    content_provider = get_content_generation_provider()
    image_provider = in_brand_colours(get_image_generation_provider(), await doctor_colours(db, project.doctor_id))

    content_by_key, carousel = await generate_project_content(
        content_provider,
        image_provider,
        project.topic,
        content_types_label(project.content_types),
        project.audience,
        project.tone,
        project.language.value,
        reference_images=await _load_reference_images(project),
        background=await _project_background(db, project),
        # The project's own assets: older "All" projects also hold an image set.
        parts={asset.key for asset in project.assets} or set(assets_for_types(project.content_types)),
        carousel_template=await carousel_template_for(db, project),
        video_seconds=project.video_seconds or DEFAULT_VIDEO_SECONDS,
        slide_count=project.slide_count or DEFAULT_CAROUSEL_SLIDES,
        carousel_backgrounds=not project.template_design,
    )

    if AssetKey.CAPTION in content_by_key:
        content_by_key[AssetKey.CAPTION] = _with_footer(content_by_key[AssetKey.CAPTION], await _caption_footer(db, project))
    if carousel is not None:
        content_by_key[AssetKey.CAROUSEL] = await attach_backgrounds(db, project, carousel)

    result = await db.execute(select(ContentAsset).where(ContentAsset.project_id == project.id))
    for asset in result.scalars().all():
        asset.content = content_by_key[asset.key]
        asset.status = AssetStatus.READY
    await db.flush()
    return prune_generated_backgrounds(project)


def _day_background(day: WeeklyPlanDay | None) -> str:
    """The news article behind a weekly-plan day, as "title: summary (publisher)" for the
    content model, so the copy explains that story rather than just its headline. Empty for
    days with no article (Trending topics, regenerated ideas)."""
    if day is None or not day.source_url or day.source_name == "Trending":
        return ""
    text = day.source_title or day.topic
    if day.source_description and day.source_description.strip():
        text += f": {day.source_description.strip()}"
    return text + (f" ({day.source_name})" if day.source_name else "")


def _doctor_brief(doctor: Doctor | None) -> str:
    """The doctor's practice, clinic area and patients, for the content model."""
    if doctor is None:
        return ""
    return doctor_brief(
        doctor.specialization, doctor.sub_speciality, doctor.credential, doctor.clinic_name, doctor.clinic_address,
        doctor.patient_mix,
    )


async def _project_background(db: DbSession, project: ContentProject) -> str:
    """What every asset is generated from besides the topic: the doctor it goes out under,
    the strategy the doctor approved and, for a weekly-plan topic, its news article."""
    article = ""
    if project.weekly_plan_day_id is not None:
        day = await db.get(WeeklyPlanDay, project.weekly_plan_day_id)
        # A day regenerated or replaced since holds a different idea (project_id cleared).
        article = _day_background(day) if day is not None and day.project_id == project.id else ""
    return generation_background(
        article=article, plan=project.strategy_text or "", doctor=_doctor_brief(await db.get(Doctor, project.doctor_id)),
    )


async def source_line(db: DbSession, project: ContentProject) -> str | None:
    """"Source: <publisher> - <url>" for a project started from a weekly-plan day that still
    holds its real news article; None otherwise. Nothing is invented: no article, no line."""
    if project.weekly_plan_day_id is None:
        return None
    day = await db.get(WeeklyPlanDay, project.weekly_plan_day_id)
    # A day regenerated or replaced since holds a different idea (project_id cleared).
    if day is None or day.project_id != project.id or not day.source_name or day.source_name == "Trending":
        return None
    return f"Source: {day.source_name}" + (f" - {day.source_url}" if day.source_url else "")


async def _caption_footer(
    db: DbSession, project: ContentProject, language: str | None = None, keywords: list[str] | None = None
) -> str:
    """What every caption carries after its words: the doctor's location keywords (always
    English, for Instagram search), then a disclaimer the doctor wrote in Content preferences.
    The news source line (source_line) is left to the studio's switch. `keywords` are the
    doctor's own, in place of the ones from their profile. `language` is kept for callers."""
    prefs = await db.scalar(select(DoctorSettings).where(DoctorSettings.doctor_id == project.doctor_id))
    doctor = await db.get(Doctor, project.doctor_id)
    if keywords is None:
        keywords = location_keywords(doctor.specialization, doctor.clinic_name, doctor.clinic_address) if doctor else []
    keywords = keywords_line(keywords)
    if prefs is None:
        return keywords
    # The news source line is off until the doctor switches it on in the studio. The stock
    # "Educational only" isn't added; a disclaimer the doctor wrote is.
    disclaimer = (prefs.disclaimer_text or "").strip()
    if not disclaimer or is_stock_disclaimer(disclaimer):
        return keywords
    return "\n\n".join(part for part in (keywords, disclaimer) if part)


def _with_footer(caption_content: dict, footer: str) -> dict:
    if not footer:
        return caption_content
    return {**caption_content, "caption": f"{caption_content.get('caption', '').rstrip()}\n\n{footer}"}


async def _load_reference_images(project: ContentProject) -> list[ReferenceImage]:
    """Reads the project's uploads back from storage for the content model. A missing
    object is skipped rather than failing generation - the images only guide visuals."""
    storage = get_storage_provider()
    images: list[ReferenceImage] = []
    for row in project.reference_images:
        try:
            images.append(ReferenceImage(media_type=row.content_type, data=await storage.read(row.storage_key)))
        except FileNotFoundError:
            logger.warning("Reference image %s for project %s is missing from storage", row.id, project.id)
    return images


async def _fill_asset(
    db: DbSession,
    asset: ContentAsset,
    project: ContentProject,
    content_provider: ContentGenerationProvider,
    image_provider: ImageGenerationProvider,
    background: str = "",
) -> None:
    # Reference images only steer visuals, so only the image-bearing assets read them back.
    references = await _load_reference_images(project) if asset.key in _VISUAL_ASSET_KEYS else []
    language = project.language.value

    if asset.key == AssetKey.CAROUSEL:
        draft = await build_carousel_draft(
            content_provider, image_provider, project.topic, content_types_label(project.content_types), project.audience, project.tone,
            reference_images=references, language=language, background=background,
            template=await carousel_template_for(db, project), slide_count=project.slide_count or DEFAULT_CAROUSEL_SLIDES,
            backgrounds=not project.template_design,
        )
        asset.content = await attach_backgrounds(db, project, draft)
        asset.status = AssetStatus.READY
        return
    if asset.key == AssetKey.POST:
        post = await content_provider.generate_post_content(
            project.topic, content_types_label(project.content_types), project.audience, project.tone,
            language=language, reference_images=references, background=background,
        )
        urls = await image_provider.generate_images_from_specs([post["image_spec"]])
        asset.content = {"urls": urls, "heading": post["heading"], "body": post["body"]}
    elif asset.key == AssetKey.IMAGES:
        count = _IMAGE_SET_SIZE
        if references:
            # Only a text-model call can look at the references, so it writes the image specs
            # first; without references these assets skip it and go straight to the image model.
            specs = await content_provider.generate_image_specs(
                project.topic, content_types_label(project.content_types), project.audience, project.tone, count,
                reference_images=references,
            )
            urls = await image_provider.generate_images_from_specs(specs)
        else:
            urls = await image_provider.generate_images(project.topic, count)
        asset.content = {"urls": urls}
    elif asset.key in (AssetKey.REEL, AssetKey.SCRIPT):
        asset.content = await content_provider.generate_video_script(
            project.topic, project.tone, language=language, background=background,
            length="reel" if asset.key == AssetKey.REEL else "video", audience=project.audience,
            seconds=project.video_seconds or DEFAULT_VIDEO_SECONDS,
        )
    elif asset.key == AssetKey.CAPTION:
        asset.content = await content_provider.generate_caption(
            project.topic, language, background=background, audience=project.audience, tone=project.tone
        )
    asset.status = AssetStatus.READY


@router.post("/{project_id}/assets/{asset_key}/regenerate", response_model=ProjectOut, dependencies=[AI_GUARD])
async def regenerate_asset(asset_key: AssetKey, project_id: int, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    project = await _get_owned_project(db, doctor.id, project_id)
    result = await db.execute(
        select(ContentAsset).where(ContentAsset.project_id == project.id, ContentAsset.key == asset_key)
    )
    asset = result.scalar_one_or_none()
    if asset is None and project.strategy_approved and asset_key in assets_for_types(project.content_types):
        # An asset the content type gained later (a video script's caption, for a project made
        # before captions came with scripts): generating it adds it.
        asset = ContentAsset(key=asset_key, status=AssetStatus.GENERATING)
        project.assets.append(asset)
        await db.flush()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found on this project")

    try:
        images_cost = _IMAGES_PER_REGENERATION.get(asset_key, 0)
        await spend(db, doctor, SpendAction.ASSET_REGENERATION, credits=4, images=images_cost, reference=f"asset:{asset.id}")
    except (QuotaExceededError, PlanUpgradeRequiredError) as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=exc.message) from exc

    asset.status = AssetStatus.GENERATING
    await db.flush()
    await _fill_asset(
        db, asset, project, get_content_generation_provider(),
        in_brand_colours(get_image_generation_provider(), await doctor_colours(db, project.doctor_id)),
        background=await _project_background(db, project),
    )
    stale = prune_generated_backgrounds(project) if asset_key == AssetKey.CAROUSEL else []
    if asset_key == AssetKey.CAPTION:
        asset.content = _with_footer(asset.content, await _caption_footer(db, project))

    await reopen_review(db, project)

    await db.commit()
    await _delete_stored(stale, doctor.id)
    return await _project_out(db, doctor.id, project.id)


# "Expand on this idea" on a script: cheaper than a regenerate, since the script stays.
_EXPAND_CREDITS = 2
_EXPAND_LIMITS = {AssetKey.REEL: EXPANDED_REEL_SECONDS, AssetKey.SCRIPT: MAX_VIDEO_SECONDS}


@router.post("/{project_id}/assets/{asset_key}/expand", response_model=ProjectOut, dependencies=[AI_GUARD])
async def expand_asset(asset_key: AssetKey, project_id: int, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    """The reel's "Expand on this idea", next to Regenerate: the same script with every line
    kept and a few sentences added that go deeper. The reel may grow past REEL_SECONDS up to
    EXPANDED_REEL_SECONDS (a video script up to MAX_VIDEO_SECONDS), its time ranges
    stretched to the new length. Reopens the review, like a regenerate."""
    limit = _EXPAND_LIMITS.get(asset_key)
    if limit is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only a reel or video script can be expanded.")
    project = await _get_owned_project(db, doctor.id, project_id)
    asset = next((a for a in project.assets if a.key == asset_key), None)
    beats = ((asset.content if asset else None) or {}).get("beats") or []
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found on this project")
    if asset.status != AssetStatus.READY or not beats:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Generate the script first.")
    now = max(script_seconds(beats) or 0, seconds_for_words(spoken_words(beats)))
    name = "reel" if asset_key == AssetKey.REEL else "video script"
    if now >= limit - 5:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This {name} already runs about {limit} seconds, as long as it can. Regenerate it for a fresh one.",
        )

    try:
        await spend(db, doctor, SpendAction.ASSET_REGENERATION, credits=_EXPAND_CREDITS, reference=f"asset:{asset.id}:expand")
    except (QuotaExceededError, PlanUpgradeRequiredError) as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=exc.message) from exc

    expanded = await get_content_generation_provider().expand_script(
        project.topic, beats, project.tone, language=project.language.value,
        background=await _project_background(db, project), audience=project.audience,
        max_words=words_for_seconds(limit),
    )
    floor = REEL_SECONDS if asset_key == AssetKey.REEL else (script_seconds(beats) or DEFAULT_VIDEO_SECONDS)
    seconds = min(limit, max(floor, now, seconds_for_words(spoken_words(expanded))))
    asset.content = {**asset.content, "beats": fit_beat_times(expanded, seconds)}

    await reopen_review(db, project)
    await db.commit()
    return await _project_out(db, doctor.id, project.id)


@router.post("/{project_id}/carousel/background", response_model=ProjectOut, dependencies=[AI_GUARD])
async def set_carousel_background(
    project_id: int, body: CarouselBackgroundRequest, doctor: CurrentDoctor, db: DbSession
) -> ProjectOut:
    """The project page's carousel choice. "image" renders fresh AI backgrounds behind the
    current slides (credits and one image); "gradient" takes every photo off the slides and
    draws the carousel on the doctor's brand gradient (free), keeping the pictures they had;
    "restore" puts those pictures back (free). The words stay as they are, in every
    language. Reopens the review, like any other carousel change."""
    project = await _get_owned_project(db, doctor.id, project_id)
    carousel = next((a for a in project.assets if a.key == AssetKey.CAROUSEL), None)
    slides = ((carousel.content if carousel else None) or {}).get("slides") or []
    if not slides:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Generate the carousel first.")

    if body.mode == "restore":
        layout = saved_backgrounds(project, carousel.content)
        if not layout:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="There are no earlier background images to go back to."
            )
    elif body.mode == "image":
        try:
            await spend(
                db, doctor, SpendAction.ASSET_REGENERATION, credits=BACKGROUND_REGENERATION_CREDITS, images=1,
                reference=f"asset:{carousel.id}:backgrounds",
            )
        except (QuotaExceededError, PlanUpgradeRequiredError) as exc:
            raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=exc.message) from exc
        rendered = await render_carousel_backgrounds(
            get_content_generation_provider(),
            in_brand_colours(get_image_generation_provider(), await doctor_colours(db, doctor.id)), project, slides,
            reference_images=await _load_reference_images(project),
        )
        layout = await store_backgrounds(db, project, rendered, len(slides))
    else:
        # No photos: the brand gradient, or (a designed template) the template's own look.
        layout = []
        prefs = await db.scalar(select(DoctorSettings).where(DoctorSettings.doctor_id == doctor.id))
        design = StudioDesign.model_validate(project.design) if project.design else default_design(project, prefs)
        if body.mode == "template":
            if project.template_layout is None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This carousel wasn't made in a template.")
            design.background = TemplateBackground()
        else:
            design.background = brand_background(prefs.brand_preferences)
        project.design = design.model_dump()

    # New lists and dicts, not in-place edits, so the JSON columns register the change.
    carousel.content = carousel_content(carousel.content, with_backgrounds(slides, layout))
    for variant in project.language_variants:
        variant.slides = with_backgrounds(variant.slides or [], layout)
    stale = prune_generated_backgrounds(project)
    await reopen_review(db, project)
    await db.commit()
    await _delete_stored(stale, doctor.id)
    return await _project_out(db, doctor.id, project.id)


@router.patch("/{project_id}/assets/{asset_key}", response_model=ProjectOut)
async def update_asset_content(
    asset_key: AssetKey, project_id: int, body: AssetContentUpdate, doctor: CurrentDoctor, db: DbSession
) -> ProjectOut:
    """Manual edit - the doctor overwrites this asset's content directly (moved a caption
    word, dragged carousel text, picked a new slide background, deleted a slide). No AI
    call, no credit spend - contrast with /regenerate above, which always calls the
    content/image providers again."""
    project = await _get_owned_project(db, doctor.id, project_id)
    result = await db.execute(
        select(ContentAsset).where(ContentAsset.project_id == project.id, ContentAsset.key == asset_key)
    )
    asset = result.scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found on this project")

    content = validate_asset_content(asset_key, body.content, asset.content)
    if asset_key == AssetKey.CAROUSEL and isinstance(content.get("slides"), list):
        # The saved pictures are the server's to keep: whatever the client sent is ignored.
        rest = {k: v for k, v in content.items() if k != "saved_backgrounds"}
        asset.content = {**rest, **carousel_content(asset.content, content["slides"])}
    else:
        asset.content = content

    await reopen_review(db, project)

    await db.commit()
    return await _project_out(db, doctor.id, project.id)


def _ensure_reference_images_editable(project: ContentProject) -> None:
    if project.strategy_approved:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reference images can only be changed before assets are generated",
        )


@router.post("/{project_id}/reference-images", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def upload_reference_image(
    project_id: int, doctor: CurrentDoctor, db: DbSession, file: UploadFile = File(...)
) -> ProjectOut:
    """Attach one reference image (scan, chart, clinic photo) from Create. Upload after
    creating the project and before approving the strategy - they're sent to the content
    model when assets are generated."""
    project = await _get_owned_project(db, doctor.id, project_id)
    _ensure_reference_images_editable(project)
    if len(project.reference_images) >= MAX_REFERENCE_IMAGES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"A project can have at most {MAX_REFERENCE_IMAGES} reference images",
        )

    stored = await store_uploaded_image(
        file, f"reference-images/{doctor.id}/{project.id}", MAX_REFERENCE_IMAGE_BYTES, "3.75MB"
    )
    project.reference_images.append(
        ProjectReferenceImage(
            doctor_id=doctor.id,
            storage_key=stored.key,
            content_type=stored.content_type,
            size_bytes=stored.size_bytes,
            original_filename=safe_filename(file.filename),
        )
    )
    await db.commit()
    return await _project_out(db, doctor.id, project.id)


@router.delete("/{project_id}/reference-images/{image_id}", response_model=ProjectOut)
async def delete_reference_image(project_id: int, image_id: int, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    project = await _get_owned_project(db, doctor.id, project_id)
    _ensure_reference_images_editable(project)
    image = next((i for i in project.reference_images if i.id == image_id), None)
    if image is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reference image not found on this project")

    storage_key = image.storage_key
    project.reference_images.remove(image)
    await db.commit()
    await delete_stored_image(storage_key, f"reference-images/{doctor.id}/")
    return await _project_out(db, doctor.id, project.id)


# Statuses in which content waits for the doctor's approval.
_APPROVABLE = (ProjectStatus.IN_REVIEW, ProjectStatus.AWAITING_APPROVAL)

# What goes to Instagram or Facebook: finished pictures with their caption. A reel or video
# script is something to film, so it is only ever saved to the device.
_POSTABLE_ASSETS = {AssetKey.CAROUSEL, AssetKey.POST, AssetKey.IMAGES}
_SOCIAL_ASSETS = _POSTABLE_ASSETS | {AssetKey.CAPTION}


@router.post("/{project_id}/review", response_model=ProjectOut)
async def mark_reviewed(project_id: int, body: MarkReviewedRequest, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    """The review tick on the project page. It is there only while the content waits for
    approval: approved content keeps its tick (an edit or regeneration reopens the review)."""
    project = await _get_owned_project(db, doctor.id, project_id)
    if project.status not in _APPROVABLE or not project.assets:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only generated content waiting for approval can be marked as reviewed.",
        )
    project.reviewed = body.reviewed
    await db.commit()
    return await _project_out(db, doctor.id, project.id)


async def lock_project(db: DbSession, project: ContentProject) -> None:
    """Locks the project's row until the transaction ends and re-reads its state, so two
    approvals at the same moment (two tabs, the app and the email) run one after the other:
    the second sees it already approved instead of charging again."""
    await db.execute(select(ContentProject.id).where(ContentProject.id == project.id).with_for_update())
    await db.refresh(project, ["status", "reviewed"])


async def approve_project(db: DbSession, doctor: Doctor, project: ContentProject) -> None:
    """The approval itself, in the app or from the doctor's approval email: needs a confirmed
    review and every asset ready, and costs APPROVAL_CREDITS. Approving in the app (also from
    Awaiting Approval) withdraws any email still asking for it. The caller commits."""
    await lock_project(db, project)
    if project.status not in _APPROVABLE or not project.assets:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only content waiting for approval can be approved")
    if not project.reviewed:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Confirm review before approving")
    if any(a.status != AssetStatus.READY for a in project.assets):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="All assets must be ready before approving")

    try:
        await spend(db, doctor, SpendAction.CONTENT_APPROVAL, credits=APPROVAL_CREDITS, reference=f"project:{project.id}")
    except (QuotaExceededError, PlanUpgradeRequiredError) as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=exc.message) from exc

    await void_pending(db, [project.id])
    project.status = ProjectStatus.APPROVED
    project.approval_comment = None  # an earlier change request is answered by this approval


@router.post("/{project_id}/approve", response_model=ProjectOut)
async def approve_content(project_id: int, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    """Approve in the app: also the doctor's "Skip, I'm the doctor" path for a project
    that is Awaiting Approval by email."""
    project = await _get_owned_project(db, doctor.id, project_id)
    await approve_project(db, doctor, project)
    await db.commit()
    return await _project_out(db, doctor.id, project.id)


# The short content labels the admin panel's publishing history filters on.
_PUBLISHED_CONTENT_LABEL = {
    ContentType.CAROUSEL: "carousel",
    ContentType.SINGLE_POST: "post",
    ContentType.REEL_CONTENT: "reel",
    ContentType.VIDEO_SCRIPT: "script",
    ContentType.IMAGES: "images",
    ContentType.ALL: "all",
}


@router.post("/{project_id}/export", response_model=ProjectOut)
async def export_project(project_id: int, body: ExportRequest, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    project = await _get_owned_project(db, doctor.id, project_id)
    await lock_project(db, project)  # two exports at once run one after the other
    if project.status not in (ProjectStatus.APPROVED, ProjectStatus.EXPORTED):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Approve content before exporting")

    destinations = list(dict.fromkeys(body.destinations))
    if settings.single_export_destination and len(destinations) > 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Export to one destination at a time.",
        )
    social = [d for d in destinations if d != ExportDestination.DEVICE]
    if social and not any(a.key in _POSTABLE_ASSETS for a in project.assets):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This content has no pictures to post. Save it to your device instead.",
        )

    social_provider = get_social_publish_provider()
    content_type = _PUBLISHED_CONTENT_LABEL.get(project.content_type, project.content_type.value.lower())
    for destination in destinations:
        if destination == ExportDestination.DEVICE:
            await admin_events.record_publish(
                doctor_id=doctor.id, project_id=project.id, destination=destination.value, content_type=content_type,
                status="downloaded",
            )
            continue
        remote_ids: list[str] = []
        try:
            for asset in project.assets:
                if asset.key not in _SOCIAL_ASSETS:
                    continue
                content = asset.content
                if asset.key == AssetKey.CAPTION and content:
                    # Hashtags aren't shown or posted any more (the caption carries its keywords).
                    content = {k: v for k, v in content.items() if k != "hashtags"}
                # The same asset, content and destination always carry the same key, so a real
                # publisher can refuse a repeat (a retry after a partial failure, a double click).
                key = hashlib.sha256(
                    json.dumps([asset.id, destination.value, content], sort_keys=True, default=str).encode()
                ).hexdigest()
                result = await social_provider.publish_asset(
                    doctor.id, destination.value, {"id": asset.id, "content": content, "idempotency_key": key}
                )
                if result.get("remote_id"):
                    remote_ids.append(str(result["remote_id"]))
        except Exception as exc:
            # The admin's publishing history and failure alert need the failed attempt too.
            await admin_events.record_publish(
                doctor_id=doctor.id, project_id=project.id, destination=destination.value, content_type=content_type,
                status="failed", remote_id=remote_ids[0] if remote_ids else None, error=admin_events.error_note(exc),
            )
            raise
        await admin_events.record_publish(
            doctor_id=doctor.id, project_id=project.id, destination=destination.value, content_type=content_type,
            status="published", remote_id=remote_ids[0] if remote_ids else None,
        )

    project.status = ProjectStatus.EXPORTED
    await db.commit()
    return await _project_out(db, doctor.id, project.id)


async def _project_out(db: DbSession, doctor_id: int, project_id: int) -> ProjectOut:
    project = await _get_owned_project(db, doctor_id, project_id)
    return ProjectOut.model_validate(project)
