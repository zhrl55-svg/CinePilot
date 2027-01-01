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
    replace_shot_ref,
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


MAX_VISION_PER_CALL = 6


class AnalyzeRefsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    force: bool = False
    ref_ids: list[str] | None = Field(default=None, max_length=20)


@router.post("/shots/{shot_id}/reference-images/analyze")
def analyze_shot_reference_images(shot_id: str, payload: AnalyzeRefsBody | None = None, db: Session = Depends(get_db)):
    """Vision-describe the shot's reference / first-frame / last-frame images (cached per file)."""
    from app.services.image_vision import analyze_ref, apply_vision_to_cards, shot_analysis_lock, vision_available, vision_is_fresh

    shot = _shot_or_404(db, shot_id)
    body = payload or AnalyzeRefsBody()
    available, reason = vision_available()
    if not available:
        return {
            "items": [ref_to_dict(r) for r in list_shot_refs(db, shot.id)], "analyzed": 0, "skipped": 0, "failed": 0,
            "remaining": 0, "vision_available": False, "message": reason, "errors": [], "cards_updated": False,
        }
    with shot_analysis_lock(shot.id):
        refs = list_shot_refs(db, shot.id)
        for r in refs:
            try:
                db.refresh(r)  # another request may have just finished analyzing (or uploaded) while we waited
            except Exception:
                pass
        if body.ref_ids:
            want = set(body.ref_ids)
            refs = [r for r in refs if r.id in want]
        order = {"first_frame": 0, "last_frame": 1}
        targets = [r for r in refs if body.force or not vision_is_fresh(r)]
        targets.sort(key=lambda r: (order.get(r.role, 2), r.order_index or 0))
        batch = targets[:MAX_VISION_PER_CALL]
        counts = {"analyzed": 0, "skipped": 0 if body.force else max(0, len(refs) - len(targets)), "failed": 0}
        errors: list[str] = []
        for r in batch:
            status, err = analyze_ref(db, r, force=body.force)
            if status == "analyzed":
                counts["analyzed"] += 1
            elif status == "skipped":
                counts["skipped"] += 1
            else:
                counts["failed"] += 1
                if err:
                    errors.append(f"{r.original_name}: {err}")
        cards_changed = apply_vision_to_cards(db, shot, refs=list_shot_refs(db, shot.id)) if counts["analyzed"] else False
        db.commit()
        attempted = {r.id for r in batch}
        remaining = sum(1 for r in list_shot_refs(db, shot.id) if r.id not in attempted and (body.force or not vision_is_fresh(r)))
    return {
        "items": [ref_to_dict(r) for r in list_shot_refs(db, shot.id)], **counts, "remaining": remaining,
        "vision_available": True, "errors": errors, "cards_updated": cards_changed,
    }


@router.post("/reference-images/{ref_id}/analyze")
def analyze_single_reference_image(ref_id: str, db: Session = Depends(get_db)):
    """Force re-run the vision description of one reference image."""
    from app.services.image_vision import analyze_ref, apply_vision_to_cards, shot_analysis_lock, vision_available

    ref = _ref_or_404(db, ref_id)
    available, reason = vision_available()
    if not available:
        return {"item": ref_to_dict(ref), "analyzed": 0, "status": "unavailable", "vision_available": False, "message": reason}
    with shot_analysis_lock(ref.shot_id):
        try:
            db.refresh(ref)
        except Exception:
            pass
        status, err = analyze_ref(db, ref, force=True)
        shot = db.get(Shot, ref.shot_id)
        cards_changed = apply_vision_to_cards(db, shot, refs=list_shot_refs(db, ref.shot_id)) if status == "analyzed" and shot else False
        db.commit()
    return {
        "item": ref_to_dict(ref), "analyzed": 1 if status == "analyzed" else 0, "status": status,
        "vision_available": True, "error": err, "cards_updated": cards_changed,
    }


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


@router.post("/reference-images/{ref_id}/replace")
async def replace_reference_image(
    ref_id: str,
    request: Request,
    filename: str = Query(default="", max_length=255),
    db: Session = Depends(get_db),
):
    """Replace the image file of an existing reference image in place (keeps id, role and order).

    Clears the cached vision description; auto-filled character/scene card text derived from the old image
    is removed so the next vision analysis / prompt compilation reflects the new picture.
    """
    from app.services.image_vision import resync_cards_from_refs

    ref = _ref_or_404(db, ref_id)
    data = await request.body()
    if len(data) > MAX_REF_BYTES:
        raise ApiError(413, "PAYLOAD_TOO_LARGE", "单张参考图不能超过 25MB")
    replace_shot_ref(db, ref, data, filename)
    shot = db.get(Shot, ref.shot_id)
    cards_changed = resync_cards_from_refs(db, shot) if shot is not None else False
    db.commit()
    return {"item": ref_to_dict(ref), "items": [ref_to_dict(r) for r in list_shot_refs(db, ref.shot_id)], "cards_updated": cards_changed}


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
    ref = _ref_or_404(db, ref_id)
    shot = db.get(Shot, ref.shot_id)
    delete_shot_ref(db, ref)
    if shot is not None:
        from app.services.image_vision import resync_cards_from_refs
        resync_cards_from_refs(db, shot)
    db.commit()
    return Response(status_code=204)


class MoveRefBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref_ids: list[str] = Field(min_length=1, max_length=20)
    target_shot_id: str = Field(min_length=1, max_length=64)
    mode: str = Field(default="move", pattern="^(move|copy)$")


@router.post("/shots/{shot_id}/reference-images/move")
def move_or_copy_reference_images(shot_id: str, payload: MoveRefBody, db: Session = Depends(get_db)):
    """Move (or copy) selected reference images to another shot in the same project."""
    import uuid

    from app.services.shot_refs import _EXT_FOR_MIME, MAX_REFS_PER_SHOT, refs_root

    src_shot = _shot_or_404(db, shot_id)
    dst_shot = _shot_or_404(db, payload.target_shot_id)
    if src_shot.project_id != dst_shot.project_id:
        raise ApiError(422, "CROSS_PROJECT_REFERENCE", "参考图只能在同一项目内的镜头之间移动")

    dst_existing = list_shot_refs(db, dst_shot.id)
    room = MAX_REFS_PER_SHOT - len(dst_existing)
    moving = []
    for rid in payload.ref_ids:
        r = _ref_or_404(db, rid)
        if r.project_id != src_shot.project_id:
            raise ApiError(422, "CROSS_PROJECT_REFERENCE", "参考图不属于当前项目")
        if r.shot_id != src_shot.id:
            continue
        moving.append(r)
    if not moving:
        raise ApiError(404, "REF_IMAGE_NOT_FOUND", "所选参考图不在当前镜头下")

    mode_label = "复制" if payload.mode == "copy" else "移动"
    if len(moving) > room:
        raise ApiError(409, "REF_IMAGE_LIMIT", f"目标镜头已有 {len(dst_existing)} 张参考图，最多还能容纳 {max(0, room)} 张，本次需{mode_label} {len(moving)} 张（每镜头上限 {MAX_REFS_PER_SHOT} 张）")

    folder = refs_root() / dst_shot.project_id / dst_shot.id
    folder.mkdir(parents=True, exist_ok=True)
    cur = len(dst_existing)
    moved_roles: set[str] = set()
    for r in moving:
        src_p = Path(r.stored_path)
        data = src_p.read_bytes() if src_p.is_file() else None
        if data is None:
            raise ApiError(404, "REF_IMAGE_FILE_MISSING", f"参考图文件已丢失：{r.original_name}")
        role = r.role
        # Avoid clashing keyframe roles: if destination already has first/last frame, demote duplicate to reference
        # unless we explicitly displace old one (we choose safe demote so nothing user set is silently overwritten).
        if role in ("first_frame", "last_frame"):
            has_dst = any(x.role == role for x in dst_existing) or role in moved_roles
            if has_dst:
                role = "reference"
            else:
                moved_roles.add(role)

        ext = _EXT_FOR_MIME.get(r.mime_type, Path(r.original_name).suffix.lower() or ".png")
        dst_path = folder / f"{uuid.uuid4().hex}{ext}"
        dst_path.write_bytes(data)

        if payload.mode == "move":
            # Move underlying file and update row in-place (no orphan files left behind)
            old_path = Path(r.stored_path)
            r.shot_id = dst_shot.id
            if old_path.resolve() != dst_path.resolve():
                r.stored_path = str(dst_path.resolve())
                try:
                    if old_path.is_file():
                        old_path.unlink()
                except OSError:
                    pass
            r.role = role
            r.order_index = cur
        else:
            new_ref = ShotReferenceImage(
                project_id=dst_shot.project_id, shot_id=dst_shot.id, role=role, order_index=cur,
                original_name=r.original_name, stored_path=str(dst_path.resolve()),
                mime_type=r.mime_type, size_bytes=r.size_bytes, note=r.note or "",
                vision_json=r.vision_json,
            )
            db.add(new_ref)
        cur += 1

    # Normalize source shot order after moves
    for i, r in enumerate(list_shot_refs(db, src_shot.id)):
        r.order_index = i
    db.flush()
    from app.services.image_vision import resync_cards_from_refs
    resync_cards_from_refs(db, src_shot)
    resync_cards_from_refs(db, dst_shot)
    db.commit()
    return {
        "items": [ref_to_dict(r) for r in list_shot_refs(db, src_shot.id)],
        "target_items": [ref_to_dict(r) for r in list_shot_refs(db, dst_shot.id)],
        "moved_count": len(moving),
        "mode": payload.mode,
    }


@router.get("/reference-images/{ref_id}/file")
def reference_image_file(ref_id: str, db: Session = Depends(get_db)):
    ref = _ref_or_404(db, ref_id)
    p = Path(ref.stored_path)
    if not p.is_file():
        raise ApiError(404, "REF_IMAGE_FILE_MISSING", "参考图文件已丢失")
    return FileResponse(p, media_type=ref.mime_type, headers={"Cache-Control": "private, max-age=3600"})
