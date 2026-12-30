"""Per-shot reference image endpoints for the storyboard editor."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.db.base import get_db
from app.db.models import Shot, ShotReferenceImage
from app.services.shot_refs import (
    MAX_REF_BYTES,
    add_shot_ref,
    delete_shot_ref,
    list_project_refs,
    list_shot_refs,
    ref_to_dict,
    update_shot_ref,
)
from app.services.storyboard import get_project_or_404

router = APIRouter(prefix="/api/v1")


def _shot_or_404(db: Session, shot_id: str) -> Shot:
    shot = db.get(Shot, shot_id)
    if not shot:
        raise ApiError(404, "SHOT_NOT_FOUND")
    return shot


def _ref_or_404(db: Session, ref_id: str) -> ShotReferenceImage:
    ref = db.get(ShotReferenceImage, ref_id)
    if not ref:
        raise ApiError(404, "REF_IMAGE_NOT_FOUND", "参考图不存在")
    return ref


@router.get("/projects/{project_id}/reference-images")
def list_project_reference_images(project_id: str, db: Session = Depends(get_db)):
    get_project_or_404(db, project_id)
    return {"items": [ref_to_dict(r) for r in list_project_refs(db, project_id)]}


@router.get("/shots/{shot_id}/reference-images")
def list_reference_images(shot_id: str, db: Session = Depends(get_db)):
    _shot_or_404(db, shot_id)
    return {"items": [ref_to_dict(r) for r in list_shot_refs(db, shot_id)]}


@router.post("/shots/{shot_id}/reference-images", status_code=201)
async def upload_reference_image(
    shot_id: str,
    request: Request,
    filename: str = Query(default="", max_length=255),
    role: str = Query(default="reference", pattern="^(reference|first_frame|last_frame)$"),
    db: Session = Depends(get_db),
):
    """Upload one image as the raw request body (Content-Type: image/png|jpeg|webp). Call once per file."""
    shot = _shot_or_404(db, shot_id)
    data = await request.body()
    if len(data) > MAX_REF_BYTES:
        raise ApiError(413, "PAYLOAD_TOO_LARGE", "单张参考图不能超过 25MB")
    ref = add_shot_ref(db, shot, data, filename, role)
    db.commit()
    return ref_to_dict(ref)


class ImportLocalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_path: str = Field(min_length=1, max_length=800)
    role: str = Field(default="reference", pattern="^(reference|first_frame|last_frame)$")


@router.post("/shots/{shot_id}/reference-images/import-local", status_code=201)
def import_local_reference_image(shot_id: str, payload: ImportLocalBody, db: Session = Depends(get_db)):
    """Copy an image from a path on this computer into the shot's reference images."""
    shot = _shot_or_404(db, shot_id)
    p = Path(payload.file_path.strip().strip('"')).expanduser()
    if not p.is_file():
        raise ApiError(422, "REF_IMAGE_NOT_FOUND", f"图片文件不存在：{p}")
    if p.stat().st_size > MAX_REF_BYTES:
        raise ApiError(413, "PAYLOAD_TOO_LARGE", "单张参考图不能超过 25MB")
    ref = add_shot_ref(db, shot, p.read_bytes(), p.name, payload.role)
    db.commit()
    return ref_to_dict(ref)


class RefPatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str | None = Field(default=None, pattern="^(reference|first_frame|last_frame)$")
    note: str | None = Field(default=None, max_length=500)
    order_index: int | None = Field(default=None, ge=0, le=100)


@router.patch("/reference-images/{ref_id}")
def patch_reference_image(ref_id: str, payload: RefPatchBody, db: Session = Depends(get_db)):
    ref = update_shot_ref(db, _ref_or_404(db, ref_id), role=payload.role, note=payload.note, order_index=payload.order_index)
    db.commit()
    return {"item": ref_to_dict(ref), "items": [ref_to_dict(r) for r in list_shot_refs(db, ref.shot_id)]}


@router.delete("/reference-images/{ref_id}", status_code=204)
def remove_reference_image(ref_id: str, db: Session = Depends(get_db)):
    delete_shot_ref(db, _ref_or_404(db, ref_id))
    db.commit()
    return Response(status_code=204)


@router.get("/reference-images/{ref_id}/file")
def reference_image_file(ref_id: str, db: Session = Depends(get_db)):
    ref = _ref_or_404(db, ref_id)
    p = Path(ref.stored_path)
    if not p.is_file():
        raise ApiError(404, "REF_IMAGE_FILE_MISSING", "参考图文件已丢失")
    return FileResponse(p, media_type=ref.mime_type, headers={"Cache-Control": "private, max-age=3600"})
