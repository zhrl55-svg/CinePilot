from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.db.models import Character, Prop, Scene, Shot, ShotCharacter, ShotProp, ShotRevision

EDITABLE_SHOT_FIELDS = {
    "scene_id", "start_ms", "duration_ms", "shot_size", "camera_angle",
    "camera_motion", "name", "action", "narrative_purpose", "director_notes",
}


def get_project_or_404(db: Session, project_id: str):
    from app.db.models import Project
    p = db.get(Project, project_id)
    if not p:
        raise ApiError(404, "PROJECT_NOT_FOUND")
    return p


def validate_refs(db: Session, project_id: str, scene_id: str | None, character_ids: list[str]) -> list[Character]:
    if scene_id is not None:
        scene = db.get(Scene, scene_id)
        if not scene or scene.project_id != project_id:
            raise ApiError(400, "CROSS_PROJECT_REFERENCE", details={"field": "scene_id", "scene_id": scene_id})
    unique_ids = list(dict.fromkeys(character_ids))
    chars: list[Character] = []
    for cid in unique_ids:
        ch = db.get(Character, cid)
        if not ch or ch.project_id != project_id:
            raise ApiError(400, "CROSS_PROJECT_REFERENCE", details={"field": "character_ids", "character_id": cid})
        chars.append(ch)
    return chars


def shot_character_ids(db: Session, shot_id: str) -> list[str]:
    return list(db.scalars(select(ShotCharacter.character_id).where(ShotCharacter.shot_id == shot_id)).all())


def set_shot_characters(db: Session, shot: Shot, character_ids: list[str]) -> None:
    db.query(ShotCharacter).filter(ShotCharacter.shot_id == shot.id).delete(synchronize_session=False)
    for cid in dict.fromkeys(character_ids):
        db.add(ShotCharacter(shot_id=shot.id, character_id=cid))
    db.flush()


def shot_prop_ids(db: Session, shot_id: str) -> list[str]:
    return list(db.scalars(select(ShotProp.prop_id).where(ShotProp.shot_id == shot_id)).all())


def validate_prop_refs(db: Session, project_id: str, prop_ids: list[str]) -> list[Prop]:
    props = []
    for prop_id in dict.fromkeys(prop_ids):
        prop = db.get(Prop, prop_id)
        if not prop or prop.project_id != project_id:
            raise ApiError(400, "CROSS_PROJECT_REFERENCE", details={"field": "prop_ids", "prop_id": prop_id})
        props.append(prop)
    return props


def set_shot_props(db: Session, shot: Shot, prop_ids: list[str]) -> None:
    validate_prop_refs(db, shot.project_id, prop_ids)
    db.query(ShotProp).filter(ShotProp.shot_id == shot.id).delete(synchronize_session=False)
    for prop_id in dict.fromkeys(prop_ids):
        db.add(ShotProp(shot_id=shot.id, prop_id=prop_id))
    db.flush()


def shot_to_dict(db: Session, shot: Shot) -> dict:
    return {
        "id": shot.id,
        "name": shot.name,
        "project_id": shot.project_id,
        "scene_id": shot.scene_id,
        "character_ids": shot_character_ids(db, shot.id),
        "prop_ids": shot_prop_ids(db, shot.id),
        "order_index": shot.order_index,
        "start_ms": shot.start_ms,
        "duration_ms": shot.duration_ms,
        "shot_size": shot.shot_size,
        "camera_angle": shot.camera_angle,
        "camera_motion": shot.camera_motion,
        "action": shot.action,
        "narrative_purpose": shot.narrative_purpose,
        "director_notes": shot.director_notes,
        "review_status": shot.review_status,
        "review_note": shot.review_note,
        "version": shot.version,
        "created_at": shot.created_at,
        "updated_at": shot.updated_at,
    }


def list_project_shots(db: Session, project_id: str) -> list[Shot]:
    return list(db.scalars(
        select(Shot).where(Shot.project_id == project_id).order_by(Shot.order_index.asc(), Shot.id.asc())
    ).all())


def snapshot_shot_dict(db: Session, shot: Shot) -> dict:
    d = shot_to_dict(db, shot)
    # created_at / updated_at are timestamps, not creative fields
    d.pop("created_at", None)
    d.pop("updated_at", None)
    return d


def record_shot_revision(db: Session, shot: Shot, change_reason: str = "manual_edit") -> ShotRevision:
    """Persist an immutable snapshot row whose revision_no equals the shot's current version."""
    existing = db.scalar(
        select(ShotRevision).where(ShotRevision.shot_id == shot.id, ShotRevision.revision_no == shot.version)
    )
    snap = snapshot_shot_dict(db, shot)
    if existing:
        return existing
    row = ShotRevision(shot_id=shot.id, revision_no=shot.version, snapshot=snap, change_reason=change_reason)
    db.add(row)
    return row


def apply_shot_snapshot(db: Session, shot: Shot, snapshot: dict) -> None:
    for key in EDITABLE_SHOT_FIELDS:
        if key in snapshot:
            setattr(shot, key, snapshot[key])
    if "character_ids" in snapshot and isinstance(snapshot["character_ids"], list):
        set_shot_characters(db, shot, snapshot["character_ids"])
    if "prop_ids" in snapshot and isinstance(snapshot["prop_ids"], list):
        set_shot_props(db, shot, snapshot["prop_ids"])
    normalize_order_and_timeline(list_project_shots(db, shot.project_id))


def normalize_order_and_timeline(shots: list[Shot], *, recalculate_timeline: bool = False) -> None:
    """After create/apply, renumber order_index 0..n-1; optionally pack start_ms contiguously."""
    ordered = sorted(shots, key=lambda s: (s.order_index, s.id))
    cursor_ms = 0
    for idx, s in enumerate(ordered):
        s.order_index = idx
        if recalculate_timeline:
            s.start_ms = cursor_ms
            cursor_ms += s.duration_ms


def timeline_issues(shots: list[Shot]) -> list[dict]:
    issues: list[dict] = []
    ordered = sorted(shots, key=lambda s: s.order_index)
    prev_end = 0
    for i, s in enumerate(ordered):
        if s.start_ms < prev_end and i > 0:
            issues.append({
                "severity": "error",
                "code": "TIMELINE_OVERLAP",
                "shot_id": s.id,
                "expected": prev_end,
                "actual": s.start_ms,
                "explanation": f"镜头开始时间 {s.start_ms}ms 早于前一镜头结束时间 {prev_end}ms",
                "proposed_action": "调整镜头开始时间或时长，消除时间重叠",
            })
        elif i > 0 and s.start_ms > prev_end:
            issues.append({
                "severity": "warning",
                "code": "TIMELINE_GAP",
                "shot_id": s.id,
                "expected": prev_end,
                "actual": s.start_ms,
                "explanation": f"镜头之间存在 {s.start_ms - prev_end}ms 时间空隙",
                "proposed_action": "确认是否保留空隙；如需紧凑衔接可调整开始时间",
            })
        prev_end = max(prev_end, s.start_ms + s.duration_ms)
    return issues
