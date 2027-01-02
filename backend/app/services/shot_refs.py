"""Storyboard shot reference images: storage, validation, ordering and generation helpers.

Files live under backend/data/shot_refs/<project_id>/<shot_id>/<uuid>.<ext> (data/ is git-ignored).
"""
from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.db.models import Shot, ShotReferenceImage
from app.image_limits import MAX_IMAGE_BYTES

MAX_REF_BYTES = MAX_IMAGE_BYTES
MAX_REFS_PER_SHOT = 9
ROLES = ("reference", "first_frame", "last_frame")
ROLE_LABELS = {"reference": "参考图", "first_frame": "首帧", "last_frame": "尾帧"}
_EXT_FOR_MIME = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}


def refs_root() -> Path:
    return Path(__file__).resolve().parents[2] / "data" / "shot_refs"


def sniff_image_mime(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def ref_to_dict(r: ShotReferenceImage) -> dict:
    from app.services.image_vision import load_vision, vision_description_en

    v = load_vision(r)
    return {
        "id": r.id, "project_id": r.project_id, "shot_id": r.shot_id, "role": r.role,
        "role_label": ROLE_LABELS.get(r.role, r.role), "order_index": r.order_index,
        "original_name": r.original_name, "mime_type": r.mime_type, "size_bytes": r.size_bytes,
        "note": r.note, "file_url": f"/api/v1/reference-images/{r.id}/file",
        "vision": v, "vision_summary": (v.get("summary") or "") if v else "",
        "vision_description": vision_description_en(v) if v else "",
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def list_shot_refs(db: Session, shot_id: str) -> list[ShotReferenceImage]:
    return list(db.scalars(
        select(ShotReferenceImage).where(ShotReferenceImage.shot_id == shot_id).order_by(ShotReferenceImage.order_index, ShotReferenceImage.created_at)
    ).all())


def list_project_refs(db: Session, project_id: str) -> list[ShotReferenceImage]:
    return list(db.scalars(
        select(ShotReferenceImage).where(ShotReferenceImage.project_id == project_id).order_by(ShotReferenceImage.shot_id, ShotReferenceImage.order_index)
    ).all())


def _normalize_order(refs: list[ShotReferenceImage]) -> None:
    for i, r in enumerate(refs):
        r.order_index = i


def add_shot_ref(db: Session, shot: Shot, data: bytes, original_name: str, role: str = "reference", note: str = "") -> ShotReferenceImage:
    if role not in ROLES:
        raise ApiError(422, "VALIDATION_ERROR", f"参考图角色只能是 {' / '.join(ROLES)}")
    if not data:
        raise ApiError(422, "VALIDATION_ERROR", "参考图内容为空")
    if len(data) > MAX_REF_BYTES:
        raise ApiError(413, "PAYLOAD_TOO_LARGE", "单张参考图不能超过 25MB")
    mime = sniff_image_mime(data)
    if not mime:
        raise ApiError(422, "REF_IMAGE_UNSUPPORTED", "参考图仅支持 PNG / JPG / WEBP 图片")
    existing = list_shot_refs(db, shot.id)
    if len(existing) >= MAX_REFS_PER_SHOT:
        raise ApiError(409, "REF_IMAGE_LIMIT", f"每个镜头最多 {MAX_REFS_PER_SHOT} 张参考图")
    if role in ("first_frame", "last_frame"):
        for r in existing:  # a shot has at most one first frame and one last frame
            if r.role == role:
                r.role = "reference"
    folder = refs_root() / shot.project_id / shot.id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}{_EXT_FOR_MIME[mime]}"
    path.write_bytes(data)
    ref = ShotReferenceImage(
        project_id=shot.project_id, shot_id=shot.id, role=role, order_index=len(existing),
        original_name=(Path(original_name or "").name or path.name)[:255], stored_path=str(path.resolve()),
        mime_type=mime, size_bytes=len(data), note=(note or "")[:500],
    )
    db.add(ref)
    db.flush()
    return ref


def replace_shot_ref(db: Session, ref: ShotReferenceImage, data: bytes, original_name: str = "") -> ShotReferenceImage:
    """Replace the stored image file of an existing reference image in place (keeps id, role and order)."""
    if not data:
        raise ApiError(422, "VALIDATION_ERROR", "参考图内容为空")
    if len(data) > MAX_REF_BYTES:
        raise ApiError(413, "PAYLOAD_TOO_LARGE", "单张参考图不能超过 25MB")
    mime = sniff_image_mime(data)
    if not mime:
        raise ApiError(422, "REF_IMAGE_UNSUPPORTED", "参考图仅支持 PNG / JPG / WEBP 图片")
    old_path = ref.stored_path
    folder = Path(old_path).parent
    folder.mkdir(parents=True, exist_ok=True)
    new_path = folder / f"{uuid.uuid4().hex}{_EXT_FOR_MIME[mime]}"
    new_path.write_bytes(data)
    ref.stored_path = str(new_path.resolve())
    ref.mime_type = mime
    ref.size_bytes = len(data)
    if original_name:
        ref.original_name = (Path(original_name).name or new_path.name)[:255]
    ref.vision_json = None
    db.add(ref)
    db.flush()
    _unlink_quiet(old_path)
    return ref


def update_shot_ref(db: Session, ref: ShotReferenceImage, *, role: str | None = None, note: str | None = None, order_index: int | None = None) -> ShotReferenceImage:
    refs = list_shot_refs(db, ref.shot_id)
    if role is not None:
        if role not in ROLES:
            raise ApiError(422, "VALIDATION_ERROR", f"参考图角色只能是 {' / '.join(ROLES)}")
        if role in ("first_frame", "last_frame"):
            for r in refs:
                if r.id != ref.id and r.role == role:
                    r.role = "reference"
        ref.role = role
    if note is not None:
        ref.note = note[:500]
    if order_index is not None:
        others = [r for r in refs if r.id != ref.id]
        pos = max(0, min(int(order_index), len(others)))
        others.insert(pos, ref)
        _normalize_order(others)
    db.flush()
    return ref


def _unlink_quiet(path: str) -> None:
    try:
        p = Path(path)
        if p.is_file() and refs_root().resolve() in p.resolve().parents:
            p.unlink()
    except OSError:
        pass


def delete_shot_ref(db: Session, ref: ShotReferenceImage) -> None:
    shot_id, path = ref.shot_id, ref.stored_path
    db.delete(ref)
    db.flush()
    _normalize_order(list_shot_refs(db, shot_id))
    _unlink_quiet(path)


def cleanup_orphan_files(db: Session, project_id: str) -> int:
    """Remove stored files whose DB rows are gone (e.g. after shots were deleted or replaced)."""
    root = refs_root() / project_id
    if not root.is_dir():
        return 0
    keep = {str(Path(r.stored_path).resolve()) for r in list_project_refs(db, project_id)}
    removed = 0
    for f in root.rglob("*"):
        if f.is_file() and str(f.resolve()) not in keep:
            try:
                f.unlink()
                removed += 1
            except OSError:
                pass
    for d in sorted((x for x in root.rglob("*") if x.is_dir()), key=lambda x: len(x.parts), reverse=True):
        if not any(d.iterdir()):
            d.rmdir()
    return removed


def remove_project_ref_dir(project_id: str) -> None:
    root = refs_root() / project_id
    if root.is_dir() and refs_root().resolve() in root.resolve().parents:
        shutil.rmtree(root, ignore_errors=True)


def generation_refs(db: Session, shot: Shot) -> dict[str, list[ShotReferenceImage]]:
    """Existing reference image files of a shot grouped by role (missing files are skipped)."""
    out: dict[str, list[ShotReferenceImage]] = {"reference": [], "first_frame": [], "last_frame": [], "all": []}
    for r in list_shot_refs(db, shot.id):
        if Path(r.stored_path).is_file():
            out.setdefault(r.role, []).append(r)
            out["all"].append(r)
    return out
