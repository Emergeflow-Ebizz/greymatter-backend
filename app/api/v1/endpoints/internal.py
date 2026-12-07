"""Endpoints for the admin panel's backend (docore-admin-backend), not for doctors.

Every call must carry X-Internal-Key equal to INTERNAL_API_KEY; with no key configured
these endpoints don't exist (404), so a deployment that doesn't use the admin panel
exposes nothing.
"""

import hmac
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.api.v1.endpoints.projects import _GENERATION_LOCK, _delete_stored, _generate_all_assets
from app.core.config import settings
from app.core.deps import DbSession
from app.models.enums import AssetStatus, ContentType, ProjectStatus
from app.models.project import ContentAsset, ContentProject
from app.models.template import Template
from app.services import admin_events
from app.services.approvals import reopen_review
from app.services.content_package_pipeline import assets_for_types
from app.services.image_uploads import delete_stored_image
from app.services import design_placeholders
from app.services.template_designs import (
    MAX_DESIGN_BYTES,
    DesignError,
    PlaceholderError,
    background_urls,
    design_urls,
    save_design,
    update_placeholders,
)

logger = logging.getLogger(__name__)


async def _delete_design_pages(template_id: int, keys: list[str]) -> None:
    for key in keys:
        await delete_stored_image(key, f"template-designs/{template_id}/")


async def require_internal_key(x_internal_key: Annotated[str | None, Header()] = None) -> None:
    if not settings.internal_api_key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    if not x_internal_key or not hmac.compare_digest(x_internal_key, settings.internal_api_key):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid internal key")


router = APIRouter(prefix="/internal", tags=["internal"], dependencies=[Depends(require_internal_key)], include_in_schema=False)

# Once the doctor has approved or sent the content, a retry would overwrite what they signed off.
_NOT_RETRYABLE = {ProjectStatus.AWAITING_APPROVAL, ProjectStatus.APPROVED, ProjectStatus.EXPORTED}


@router.post("/projects/{project_id}/retry-generation")
async def retry_generation(project_id: int, db: DbSession) -> dict:
    """Generates the project's content again, as the doctor's own "approve strategy" (a
    first generation) or "regenerate all" (content already there) would, without charging
    the doctor: an admin asked for it after a failure. All or nothing, like those: if it
    fails again, nothing changes and the error comes back."""
    await db.execute(select(func.pg_advisory_xact_lock(_GENERATION_LOCK, project_id)))
    project = await db.scalar(
        select(ContentProject)
        .options(
            selectinload(ContentProject.assets),
            selectinload(ContentProject.reference_images),
            selectinload(ContentProject.language_variants),
            selectinload(ContentProject.studio_images),
        )
        .where(ContentProject.id == project_id)
    )
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    admin_events.attribute(doctor_id=project.doctor_id, project_id=project.id)
    if project.status in _NOT_RETRYABLE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This project is {project.status.value}. Content the doctor has approved or sent isn't regenerated.",
        )
    if project.draft_state is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The doctor hasn't finished creating this project yet.")
    if not (project.strategy_text or "").strip():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="There's no content plan to generate from yet.")

    first_generation = not project.strategy_approved or not project.assets
    if first_generation:
        project.strategy_approved = True
        for asset in list(project.assets):
            project.assets.remove(asset)
        for key in assets_for_types(project.content_types):
            project.assets.append(ContentAsset(key=key, status=AssetStatus.GENERATING))
    else:
        for asset in project.assets:
            asset.status = AssetStatus.GENERATING
        await reopen_review(db, project)
    project.status = ProjectStatus.GENERATING
    await db.flush()

    try:
        stale = await _generate_all_assets(db, project)
    except Exception as exc:
        await db.rollback()
        logger.warning("Admin retry of project %s failed", project_id, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Generation failed again: {admin_events.error_note(exc)}"
        ) from exc
    project.status = ProjectStatus.IN_REVIEW
    project.reviewed = False
    await db.commit()
    await _delete_stored(stale, project.doctor_id)
    return {"project_id": project.id, "status": project.status.value, "first_generation": first_generation}


# ---------- Uploaded template designs ----------

def _design_out(template: Template) -> dict:
    """The design for the admin panel: `pages` as designed (page 1 = the cover); with
    placeholders, also `backgrounds` (the pages without their text, behind the slides),
    the page `size` in points and each page's `placeholders`."""
    spec = template.design_spec or {}
    pages = spec.get("pages")
    return {
        "template_id": template.id,
        "pages": design_urls(template),
        "backgrounds": background_urls(template) if pages else [],
        "size": spec.get("size"),
        "placeholders": design_placeholders.public(pages) if pages else None,
    }


async def _design_template(db: DbSession, template_id: int) -> Template:
    template = await db.get(Template, template_id, with_for_update=True)
    if template is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    return template


@router.get("/templates/{template_id}/design")
async def get_template_design(template_id: int, db: DbSession) -> dict:
    """The template's uploaded design as page URLs a browser can load now."""
    template = await db.get(Template, template_id)
    if template is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    return _design_out(template)


@router.put("/templates/{template_id}/design")
async def upload_template_design(template_id: int, db: DbSession, file: UploadFile = File(...)) -> dict:
    """Sets the template's design from a PDF (one page per slide) or a PNG/JPG. Projects
    already made with the template keep their copy of the old pages."""
    template = await _design_template(db, template_id)
    if template.layout:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This template uses a built-in design. Set its design to none before uploading your own.",
        )
    if template.category != ContentType.CAROUSEL:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Designs are for carousel templates only.")
    data = await file.read(MAX_DESIGN_BYTES + 1)
    try:
        replaced = await save_design(template, data)
    except DesignError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    await db.commit()
    await _delete_design_pages(template_id, replaced)
    return _design_out(template)


class PlaceholderEdits(BaseModel):
    placeholders: list[dict] = Field(min_length=1, max_length=400)
    """Each {"id": "p1-2", field: value, ...}: role (content | brand | fixed), name, hint,
    max_chars, source (a brand box's detail), font, weight, italic, size, line_height,
    color, align, uppercase, remove_decorations, x, y, w, h, angle."""


@router.patch("/templates/{template_id}/design/placeholders")
async def edit_template_placeholders(template_id: int, body: PlaceholderEdits, db: DbSession) -> dict:
    """The admin's corrections to the detected placeholders. The slide backgrounds are
    drawn again (a fixed text stays in them; content and brand text is taken out). Doctors
    see the change at once; carousels already made keep their own copy."""
    template = await _design_template(db, template_id)
    try:
        replaced = await update_placeholders(template, body.placeholders)
    except PlaceholderError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    await db.commit()
    await _delete_design_pages(template_id, replaced)
    return _design_out(template)


@router.delete("/templates/{template_id}/design")
async def remove_template_design(template_id: int, db: DbSession) -> dict:
    """Removes the uploaded design: the template becomes a plain carousel again."""
    template = await _design_template(db, template_id)
    spec = template.design_spec or {}
    replaced = list(template.design_pages or []) + list(spec.get("previews") or []) + ([spec["source"]] if spec.get("source") else [])
    template.design_pages = None
    template.design_spec = None
    await db.commit()
    await _delete_design_pages(template_id, replaced)
    return _design_out(template)
