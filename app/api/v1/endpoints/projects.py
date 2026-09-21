from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.deps import CurrentDoctor, DbSession
from app.core.exceptions import PlanUpgradeRequiredError, QuotaExceededError
from app.models.enums import (
    AssetKey,
    AssetStatus,
    Language,
    PlanTier,
    ProjectStatus,
    SpendAction,
)
from app.models.project import ContentAsset, ContentProject
from app.models.template import Template
from app.models.weekly_plan import WeeklyPlanDay
from app.schemas.project import ExportRequest, MarkReviewedRequest, ProjectCreate, ProjectListOut, ProjectOut
from app.services.providers.content_generation.base import ContentGenerationProvider
from app.services.providers.content_generation.registry import get_content_generation_provider
from app.services.providers.image_generation.base import ImageGenerationProvider
from app.services.providers.image_generation.registry import get_image_generation_provider
from app.services.providers.social_publish.registry import get_social_publish_provider
from app.services.usage_service import require_tier, spend

router = APIRouter(prefix="/projects", tags=["projects"])

_ASSET_PLAN = [
    (AssetKey.CAROUSEL, "carousel"),
    (AssetKey.IMAGES, "images"),
    (AssetKey.REEL, "reel"),
    (AssetKey.SCRIPT, "script"),
    (AssetKey.CAPTION, "caption"),
    (AssetKey.POST, "post"),
]


async def _get_owned_project(db: DbSession, doctor_id: int, project_id: int) -> ContentProject:
    result = await db.execute(
        select(ContentProject)
        .options(selectinload(ContentProject.assets))
        .where(ContentProject.id == project_id, ContentProject.doctor_id == doctor_id)
    )
    project = result.scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


@router.post("", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(body: ProjectCreate, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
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
        try:
            require_tier(doctor, template.required_tier, template.name)
        except PlanUpgradeRequiredError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.message) from exc

    provider = get_content_generation_provider()
    strategy_text = await provider.generate_strategy(body.topic, body.content_type.value, body.audience, body.tone)

    project = ContentProject(
        doctor_id=doctor.id,
        name=body.name,
        topic=body.topic,
        content_type=body.content_type,
        language=body.language,
        audience=body.audience,
        tone=body.tone,
        template_id=body.template_id,
        weekly_plan_day_id=body.weekly_plan_day_id,
        strategy_text=strategy_text,
    )
    db.add(project)
    await db.flush()

    if body.weekly_plan_day_id is not None:
        result = await db.execute(
            select(WeeklyPlanDay).where(WeeklyPlanDay.id == body.weekly_plan_day_id, WeeklyPlanDay.project_id.is_(None))
        )
        day = result.scalar_one_or_none()
        if day is not None:
            day.project_id = project.id

    await db.commit()
    return await _project_out(db, doctor.id, project.id)


@router.get("", response_model=list[ProjectListOut])
async def list_projects(doctor: CurrentDoctor, db: DbSession, status_filter: ProjectStatus | None = None) -> list[ProjectListOut]:
    query = select(ContentProject).where(ContentProject.doctor_id == doctor.id).order_by(ContentProject.updated_at.desc())
    if status_filter is not None:
        query = query.where(ContentProject.status == status_filter)
    result = await db.execute(query)
    return [ProjectListOut.model_validate(p) for p in result.scalars().all()]


@router.get("/{project_id}", response_model=ProjectOut)
async def get_project(project_id: int, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    project = await _get_owned_project(db, doctor.id, project_id)
    return ProjectOut.model_validate(project)


@router.post("/{project_id}/strategy/approve", response_model=ProjectOut)
async def approve_strategy(project_id: int, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    project = await _get_owned_project(db, doctor.id, project_id)
    if project.strategy_approved:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Strategy already approved")

    try:
        await spend(db, doctor, SpendAction.STRATEGY_APPROVAL, credits=12, images=4, reference=f"project:{project_id}")
    except (QuotaExceededError, PlanUpgradeRequiredError) as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=exc.message) from exc

    project.strategy_approved = True
    project.status = ProjectStatus.GENERATING
    for key, _ in _ASSET_PLAN:
        db.add(ContentAsset(project_id=project.id, key=key, status=AssetStatus.GENERATING))
    await db.commit()

    await _generate_all_assets(db, project)
    project.status = ProjectStatus.IN_REVIEW
    await db.commit()
    return await _project_out(db, doctor.id, project.id)


async def _generate_all_assets(db: DbSession, project: ContentProject) -> None:
    content_provider = get_content_generation_provider()
    image_provider = get_image_generation_provider()
    result = await db.execute(select(ContentAsset).where(ContentAsset.project_id == project.id))
    for asset in result.scalars().all():
        await _fill_asset(asset, project, content_provider, image_provider)
    await db.flush()


async def _fill_asset(
    asset: ContentAsset,
    project: ContentProject,
    content_provider: ContentGenerationProvider,
    image_provider: ImageGenerationProvider,
) -> None:
    if asset.key == AssetKey.CAROUSEL:
        asset.content = {"slides": await content_provider.generate_carousel_slides(project.topic, project.content_type.value)}
    elif asset.key == AssetKey.IMAGES:
        asset.content = {"urls": await image_provider.generate_images(project.topic, 4)}
    elif asset.key == AssetKey.REEL:
        asset.content = await content_provider.generate_video_script(project.topic, project.tone)
    elif asset.key == AssetKey.SCRIPT:
        asset.content = await content_provider.generate_video_script(project.topic, project.tone)
    elif asset.key == AssetKey.CAPTION:
        asset.content = await content_provider.generate_caption(project.topic, project.language.value)
    elif asset.key == AssetKey.POST:
        urls = await image_provider.generate_images(project.topic, 1)
        asset.content = {"urls": urls}
    asset.status = AssetStatus.READY


@router.post("/{project_id}/assets/{asset_key}/regenerate", response_model=ProjectOut)
async def regenerate_asset(asset_key: AssetKey, project_id: int, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    project = await _get_owned_project(db, doctor.id, project_id)
    result = await db.execute(
        select(ContentAsset).where(ContentAsset.project_id == project.id, ContentAsset.key == asset_key)
    )
    asset = result.scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found on this project")

    try:
        images_cost = 1 if asset_key in (AssetKey.IMAGES, AssetKey.POST) else 0
        await spend(db, doctor, SpendAction.ASSET_REGENERATION, credits=4, images=images_cost, reference=f"asset:{asset.id}")
    except (QuotaExceededError, PlanUpgradeRequiredError) as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=exc.message) from exc

    asset.status = AssetStatus.GENERATING
    await db.flush()
    await _fill_asset(asset, project, get_content_generation_provider(), get_image_generation_provider())

    if project.status in (ProjectStatus.APPROVED, ProjectStatus.EXPORTED):
        project.status = ProjectStatus.IN_REVIEW
        project.reviewed = False

    await db.commit()
    return await _project_out(db, doctor.id, project.id)


@router.post("/{project_id}/review", response_model=ProjectOut)
async def mark_reviewed(project_id: int, body: MarkReviewedRequest, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    project = await _get_owned_project(db, doctor.id, project_id)
    project.reviewed = body.reviewed
    await db.commit()
    return await _project_out(db, doctor.id, project.id)


@router.post("/{project_id}/approve", response_model=ProjectOut)
async def approve_content(project_id: int, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    project = await _get_owned_project(db, doctor.id, project_id)
    if not project.reviewed:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Confirm review before approving")
    if any(a.status != AssetStatus.READY for a in project.assets):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="All assets must be ready before approving")

    try:
        await spend(db, doctor, SpendAction.CONTENT_APPROVAL, credits=3, reference=f"project:{project_id}")
    except (QuotaExceededError, PlanUpgradeRequiredError) as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=exc.message) from exc

    project.status = ProjectStatus.APPROVED
    await db.commit()
    return await _project_out(db, doctor.id, project.id)


@router.post("/{project_id}/export", response_model=ProjectOut)
async def export_project(project_id: int, body: ExportRequest, doctor: CurrentDoctor, db: DbSession) -> ProjectOut:
    project = await _get_owned_project(db, doctor.id, project_id)
    if project.status not in (ProjectStatus.APPROVED, ProjectStatus.EXPORTED):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Approve content before exporting")

    social_provider = get_social_publish_provider()
    for destination in body.destinations:
        if destination == "device":
            continue
        for asset in project.assets:
            await social_provider.publish_asset(doctor.id, destination, {"id": asset.id, "content": asset.content})

    project.status = ProjectStatus.EXPORTED
    await db.commit()
    return await _project_out(db, doctor.id, project.id)


async def _project_out(db: DbSession, doctor_id: int, project_id: int) -> ProjectOut:
    project = await _get_owned_project(db, doctor_id, project_id)
    return ProjectOut.model_validate(project)
