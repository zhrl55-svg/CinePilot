import hashlib
import json
from app.services.shot_names import shot_name_from_action
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.adapters.llm import LLMConfigError, get_llm_provider
from app.api.errors import ApiError
from app.db.base import SessionLocal, get_db
from app.db.models import (
    AIJob,
    Character,
    CompiledPrompt,
    ModelCapabilityEvidence,
    ModelVersion,
    Project,
    Prop,
    Scene,
    ScriptRevision,
    Shot,
    ShotCharacter,
    ShotReferenceImage,
    ShotRevision,
)
from app.schemas.project import (
    CharacterCreate,
    CharacterRead,
    CharacterUpdate,
    CompatibilityCheckRequest,
    CompileRequest,
    ConsistencyCheckRequest,
    EvidenceCreate,
    ProjectCreate,
    ProjectRead,
    ProjectUpdate,
    SceneCreate,
    SceneRead,
    SceneUpdate,
    PropBase,
    PropRead,
    PropUpdate,
    ScriptCreate,
    ShotCreate,
    ShotOrderPayload,
    ShotPatch,
    ShotRead,
    ShotRestoreRequest,
    StoryboardJobCreate,
)
from app.services.bible import (
    CHARACTER_FIELD_ROOTS,
    SCENE_FIELD_ROOTS,
    check_character_patch,
    run_consistency_check,
    validate_locked_fields,
)
from app.services.asset_codes import add_asset_identity, ensure_project_asset_codes, next_asset_code
from app.services.asset_image_injection import sync_adopted_images_to_shot
from app.services.draft_assets import bind_shot_to_assets, ensure_draft_assets
from app.services.exporting import build_export_bundle, import_bundle, render_csv, render_markdown
from app.services.model_registry import check_compatibility, compile_prompt_for, ensure_seed_models, get_model_or_404, is_curated_model, model_to_dict
from app.services.planner import generate_storyboard_draft
from app.services.shot_refs import cleanup_orphan_files, remove_project_ref_dir
from app.services.storyboard import (
    apply_shot_snapshot,
    get_project_or_404,
    list_project_shots,
    normalize_order_and_timeline,
    record_shot_revision,
    set_shot_characters,
    set_shot_props,
    shot_character_ids,
    shot_prop_ids,
    shot_to_dict,
    timeline_issues,
    validate_refs,
    validate_prop_refs,
)
from app.settings import redact_secret, settings

router = APIRouter(prefix="/api/v1")


def _apply_project_patch(p: Project, payload: ProjectUpdate) -> None:
    for k, v in payload.model_dump(exclude_unset=True).items():
        if v is None:
            raise ApiError(422, "INVALID_CHANGE_FIELD", f"字段 {k} 不能为 null", details={"field": k})
        setattr(p, k, v)
    p.revision += 1


@router.get("/health")
def health():
    return {"status": "ok", "service": "cinepilot-api"}


@router.post("/projects", response_model=ProjectRead, status_code=201)
def create_project(payload: ProjectCreate, db: Session = Depends(get_db)):
    p = Project(**payload.model_dump())
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


@router.get("/projects", response_model=list[ProjectRead])
def list_projects(db: Session = Depends(get_db)):
    return db.scalars(select(Project).order_by(Project.created_at.desc())).all()


@router.get("/projects/{project_id}", response_model=ProjectRead)
def read_project(project_id: str, db: Session = Depends(get_db)):
    return get_project_or_404(db, project_id)


@router.patch("/projects/{project_id}", response_model=ProjectRead)
def update_project(project_id: str, payload: ProjectUpdate, db: Session = Depends(get_db)):
    p = get_project_or_404(db, project_id)
    _apply_project_patch(p, payload)
    db.commit()
    db.refresh(p)
    return p


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: str, db: Session = Depends(get_db)):
    p = get_project_or_404(db, project_id)
    # Explicit cascade cleanup (also backed by SQLite PRAGMA foreign_keys=ON).
    shot_ids = list(db.scalars(select(Shot.id).where(Shot.project_id == project_id)).all())
    if shot_ids:
        db.execute(delete(CompiledPrompt).where(CompiledPrompt.shot_id.in_(shot_ids)))
        db.execute(delete(ShotRevision).where(ShotRevision.shot_id.in_(shot_ids)))
        db.execute(delete(ShotCharacter).where(ShotCharacter.shot_id.in_(shot_ids)))
    db.execute(delete(ShotReferenceImage).where(ShotReferenceImage.project_id == project_id))
    db.execute(delete(AIJob).where(AIJob.project_id == project_id))
    db.execute(delete(ScriptRevision).where(ScriptRevision.project_id == project_id))
    db.execute(delete(Shot).where(Shot.project_id == project_id))
    db.execute(delete(Character).where(Character.project_id == project_id))
    db.execute(delete(Scene).where(Scene.project_id == project_id))
    db.delete(p)
    db.commit()
    remove_project_ref_dir(project_id)
    return Response(status_code=204)


@router.post("/projects/{project_id}/scripts", status_code=201)
def create_script(project_id: str, payload: ScriptCreate, db: Session = Depends(get_db)):
    get_project_or_404(db, project_id)
    revision = (db.scalar(select(func.max(ScriptRevision.revision_no)).where(ScriptRevision.project_id == project_id)) or 0) + 1
    item = ScriptRevision(project_id=project_id, revision_no=revision, **payload.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return {"id": item.id, "project_id": project_id, "revision_no": revision, "input_type": item.input_type, "created_at": item.created_at}


@router.get("/projects/{project_id}/scripts")
def list_scripts(project_id: str, db: Session = Depends(get_db)):
    get_project_or_404(db, project_id)
    rows = db.scalars(select(ScriptRevision).where(ScriptRevision.project_id == project_id).order_by(ScriptRevision.revision_no.desc())).all()
    return [{"id": r.id, "revision_no": r.revision_no, "input_type": r.input_type, "content": r.content, "created_at": r.created_at} for r in rows]


@router.get("/projects/{project_id}/scripts/latest")
def latest_script(project_id: str, db: Session = Depends(get_db)):
    get_project_or_404(db, project_id)
    item = db.scalars(select(ScriptRevision).where(ScriptRevision.project_id == project_id).order_by(ScriptRevision.revision_no.desc())).first()
    if not item:
        raise ApiError(404, "SCRIPT_NOT_FOUND")
    return {"id": item.id, "revision_no": item.revision_no, "input_type": item.input_type, "content": item.content}


# ---------- Shots ----------

@router.get("/projects/{project_id}/shots", response_model=list[ShotRead])
def list_shots(project_id: str, db: Session = Depends(get_db)):
    get_project_or_404(db, project_id)
    return [shot_to_dict(db, s) for s in list_project_shots(db, project_id)]


@router.post("/projects/{project_id}/shots", response_model=ShotRead, status_code=201)
def create_shot(project_id: str, payload: ShotCreate, db: Session = Depends(get_db)):
    p = get_project_or_404(db, project_id)
    chars = validate_refs(db, project_id, payload.scene_id, payload.character_ids)
    validate_prop_refs(db, project_id, payload.prop_ids)
    data = payload.model_dump(exclude={"character_ids", "prop_ids"})
    data["name"] = data["name"].strip() or shot_name_from_action(data["action"])
    existing = list_project_shots(db, project_id)
    # If inserting at an existing index, shift subsequent shots so order_index stays unique and dense.
    target_order = min(payload.order_index, len(existing))
    for s in existing:
        if s.order_index >= target_order:
            s.order_index += 1
    shot = Shot(project_id=project_id, order_index=target_order, **{k: v for k, v in data.items() if k != "order_index"})
    db.add(shot)
    db.flush()
    set_shot_characters(db, shot, [c.id for c in chars])
    set_shot_props(db, shot, payload.prop_ids)
    sync_adopted_images_to_shot(db, shot)
    normalize_order_and_timeline(list_project_shots(db, project_id), recalculate_timeline=True)
    record_shot_revision(db, shot, "create")
    p.revision += 1
    db.commit()
    db.refresh(shot)
    return shot_to_dict(db, shot)


@router.put("/projects/{project_id}/shots/order")
def reorder_shots(project_id: str, payload: ShotOrderPayload, db: Session = Depends(get_db)):
    p = get_project_or_404(db, project_id)
    existing = list_project_shots(db, project_id)
    existing_ids = [s.id for s in existing]
    if payload.expected_project_revision != p.revision:
        raise ApiError(409, "PROJECT_REVISION_CONFLICT", details={"current_revision": p.revision, "expected": payload.expected_project_revision})
    if len(payload.shot_ids) != len(existing_ids) or len(set(payload.shot_ids)) != len(payload.shot_ids) or set(payload.shot_ids) != set(existing_ids):
        raise ApiError(422, "INVALID_SHOT_ORDER", details={"expected_ids": existing_ids, "received_ids": payload.shot_ids})
    by_id = {s.id: s for s in existing}
    cursor_ms = 0
    for idx, sid in enumerate(payload.shot_ids):
        s = by_id[sid]
        s.order_index = idx
        if payload.recalculate_timeline:
            s.start_ms = cursor_ms
            cursor_ms += s.duration_ms
    p.revision += 1
    db.commit()
    ordered = list_project_shots(db, project_id)
    return {
        "project_revision": p.revision,
        "shots": [shot_to_dict(db, s) for s in ordered],
        "timeline_issues": timeline_issues(ordered),
    }


@router.patch("/shots/{shot_id}", response_model=ShotRead)
def patch_shot(shot_id: str, payload: ShotPatch, db: Session = Depends(get_db)):
    shot = db.get(Shot, shot_id)
    if not shot:
        raise ApiError(404, "SHOT_NOT_FOUND")
    if shot.version != payload.expected_version:
        raise ApiError(409, "SHOT_VERSION_CONFLICT", details={"current_version": shot.version, "expected_version": payload.expected_version})

    raw_changes = payload.changes.model_dump(exclude_unset=True)
    nullable_allowed = {"scene_id"}
    clean_changes = {}
    for k, v in raw_changes.items():
        if v is None and k not in nullable_allowed:
            raise ApiError(422, "INVALID_CHANGE_FIELD", f"字段 {k} 不能为 null", details={"field": k})
        clean_changes[k] = v

    new_scene = clean_changes.get("scene_id", shot.scene_id)
    new_chars = clean_changes.get("character_ids", shot_character_ids(db, shot.id))
    validate_refs(db, shot.project_id, new_scene, new_chars)
    validate_prop_refs(db, shot.project_id, clean_changes.get("prop_ids", shot_prop_ids(db, shot.id)))

    for k, v in clean_changes.items():
        if k == "character_ids":
            set_shot_characters(db, shot, v)
        elif k == "prop_ids":
            set_shot_props(db, shot, v)
        else:
            setattr(shot, k, v)
    shot.version += 1
    if {"scene_id", "character_ids", "prop_ids"}.intersection(clean_changes):
        sync_adopted_images_to_shot(db, shot)
    record_shot_revision(db, shot, "manual_edit")
    db.commit()
    db.refresh(shot)
    return shot_to_dict(db, shot)


class GenerateShotVisualBody(BaseModel):
    expected_version: int = Field(ge=1)


@router.post("/shots/{shot_id}/generate-visual-prompt")
def generate_shot_visual(shot_id: str, payload: GenerateShotVisualBody, db: Session = Depends(get_db)):
    from app.adapters.llm import LLMError
    from app.services.image_vision import ensure_refs_described
    from app.services.shot_visual_prompt import generate_visual_prompt

    shot = db.get(Shot, shot_id)
    if not shot:
        raise ApiError(404, "SHOT_NOT_FOUND")
    if shot.version != payload.expected_version:
        raise ApiError(409, "SHOT_VERSION_CONFLICT", details={"current_version": shot.version})
    # Image analysis happens on this explicit action, after the edit has been saved.
    ensure_refs_described(db, shot, limit=9)
    try:
        prompt, mode, note = generate_visual_prompt(db, shot)
    except (LLMError, ValueError) as exc:
        raise ApiError(422, "VISUAL_PROMPT_GENERATION_FAILED", str(exc)) from exc
    db.refresh(shot)
    if shot.version != payload.expected_version:
        raise ApiError(409, "SHOT_VERSION_CONFLICT", details={"current_version": shot.version})
    shot.director_notes = prompt
    shot.version += 1
    record_shot_revision(db, shot, "generate_visual_prompt")
    db.commit()
    db.refresh(shot)
    return {**shot_to_dict(db, shot), "visual_prompt_mode": mode, "generation_note": note}


@router.get("/shots/{shot_id}/revisions")
def list_shot_revisions(shot_id: str, limit: int = Query(default=20, ge=1, le=100), db: Session = Depends(get_db)):
    shot = db.get(Shot, shot_id)
    if not shot:
        raise ApiError(404, "SHOT_NOT_FOUND")
    rows = db.scalars(
        select(ShotRevision).where(ShotRevision.shot_id == shot_id)
        .order_by(ShotRevision.revision_no.desc()).limit(limit)
    ).all()
    return {"items": [{"revision_no": r.revision_no, "snapshot": r.snapshot, "change_reason": r.change_reason, "created_at": r.created_at} for r in rows]}


@router.post("/shots/{shot_id}/revisions/{revision_no}/restore", response_model=ShotRead)
def restore_shot_revision(shot_id: str, revision_no: int, payload: ShotRestoreRequest, db: Session = Depends(get_db)):
    shot = db.get(Shot, shot_id)
    if not shot:
        raise ApiError(404, "SHOT_NOT_FOUND")
    if shot.version != payload.expected_version:
        raise ApiError(409, "SHOT_VERSION_CONFLICT", details={"current_version": shot.version})
    rev = db.scalar(select(ShotRevision).where(ShotRevision.shot_id == shot_id, ShotRevision.revision_no == revision_no))
    if not rev:
        raise ApiError(404, "REVISION_NOT_FOUND", details={"revision_no": revision_no})
    snap = dict(rev.snapshot or {})
    former_chars = snap.get("character_ids") or []
    moved_props = [cid for cid in former_chars if not db.get(Character, cid) and db.get(Prop, cid)]
    if moved_props:
        snap["character_ids"] = [cid for cid in former_chars if cid not in moved_props]
        snap["prop_ids"] = list(dict.fromkeys([*(snap.get("prop_ids") or []), *moved_props]))
    # Validate referenced scene/characters still exist and belong to this project before restoring.
    validate_refs(db, shot.project_id, snap.get("scene_id"), snap.get("character_ids") or [])
    validate_prop_refs(db, shot.project_id, snap.get("prop_ids") or [])
    apply_shot_snapshot(db, shot, snap)
    sync_adopted_images_to_shot(db, shot)
    shot.version += 1
    record_shot_revision(db, shot, f"restore_from_v{revision_no}")
    get_project_or_404(db, shot.project_id).revision += 1
    db.commit()
    db.refresh(shot)
    return shot_to_dict(db, shot)


@router.delete("/shots/{shot_id}", status_code=204)
def delete_shot(shot_id: str, db: Session = Depends(get_db)):
    shot = db.get(Shot, shot_id)
    if not shot:
        raise ApiError(404, "SHOT_NOT_FOUND")
    project_id = shot.project_id
    db.delete(shot)
    db.flush()
    db.execute(delete(ShotCharacter).where(ShotCharacter.shot_id == shot_id))
    normalize_order_and_timeline(list_project_shots(db, project_id))
    p = get_project_or_404(db, project_id)
    p.revision += 1
    db.commit()
    cleanup_orphan_files(db, project_id)
    return Response(status_code=204)


# ---------- Characters ----------

@router.get("/projects/{project_id}/characters", response_model=list[CharacterRead])
def list_characters(project_id: str, db: Session = Depends(get_db)):
    get_project_or_404(db, project_id)
    return ensure_project_asset_codes(db, project_id, "character")


@router.post("/projects/{project_id}/characters", response_model=CharacterRead, status_code=201)
def create_character(project_id: str, payload: CharacterCreate, db: Session = Depends(get_db)):
    get_project_or_404(db, project_id)
    validate_locked_fields(CHARACTER_FIELD_ROOTS, payload.locked_fields)
    existing = ensure_project_asset_codes(db, project_id, "character")
    data = payload.model_dump()
    data["appearance"] = add_asset_identity(payload.appearance, "CHAR", next_asset_code(existing, "CHAR", "appearance"), payload.name)
    item = Character(project_id=project_id, **data)
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def _get_character(db: Session, character_id: str) -> Character:
    item = db.get(Character, character_id)
    if not item:
        raise ApiError(404, "CHARACTER_NOT_FOUND")
    return item


@router.get("/characters/{character_id}", response_model=CharacterRead)
def read_character(character_id: str, db: Session = Depends(get_db)):
    return _get_character(db, character_id)


@router.patch("/characters/{character_id}", response_model=CharacterRead)
def update_character(character_id: str, payload: CharacterUpdate, db: Session = Depends(get_db)):
    item = _get_character(db, character_id)
    data = payload.model_dump(exclude={"force"}, exclude_unset=True)
    force = payload.force
    if "locked_fields" in data and data["locked_fields"] is not None:
        validate_locked_fields(CHARACTER_FIELD_ROOTS, data["locked_fields"])
    check_character_patch(item, data, force)
    for k, v in data.items():
        if v is None:
            raise ApiError(422, "INVALID_CHANGE_FIELD", f"字段 {k} 不能为 null")
        setattr(item, k, v)
    db.commit()
    db.refresh(item)
    return item


@router.delete("/characters/{character_id}", status_code=204)
def delete_character(character_id: str, force: bool = Query(default=False), db: Session = Depends(get_db)):
    item = _get_character(db, character_id)
    ref_count = db.scalar(select(func.count(ShotCharacter.shot_id)).where(ShotCharacter.character_id == character_id)) or 0
    if ref_count > 0 and not force:
        raise ApiError(409, "CHARACTER_IN_USE", details={"referenced_shots": ref_count, "hint": "解除镜头引用后重试，或传 ?force=true 确认解除引用"})
    db.execute(delete(ShotCharacter).where(ShotCharacter.character_id == character_id))
    db.delete(item)
    db.commit()
    return Response(status_code=204)


@router.post("/characters/{character_id}/convert-to-prop", response_model=PropRead)
def convert_character_to_prop(character_id: str, db: Session = Depends(get_db)):
    """Move a misclassified asset while preserving its ID, images and shot links."""
    from app.db.models import AssetImage, AssetImageGenerationJob, ShotProp

    character = _get_character(db, character_id)
    codes = db.scalars(select(Prop.asset_code).where(Prop.project_id == character.project_id)).all()
    number = max((int(c.split("-")[-1]) for c in codes if c.startswith("PROP-") and c.split("-")[-1].isdigit()), default=0) + 1
    code = f"PROP-{number:03d}"
    design = {**(character.appearance or {}), **(character.wardrobe or {})}
    design.pop("asset_code", None)
    if design.get("image_prompt_en"):
        design["image_prompt_en"] = f"Prop ID: {code}\nProp Name: {character.name}\n\n{design['image_prompt_en']}"
    prop = Prop(id=character.id, project_id=character.project_id, asset_code=code, name=character.name,
                description=character.description, design=design, locked_fields=[])
    db.add(prop)
    db.flush()
    shot_ids = db.scalars(select(ShotCharacter.shot_id).where(ShotCharacter.character_id == character_id)).all()
    for shot_id in shot_ids:
        db.add(ShotProp(shot_id=shot_id, prop_id=prop.id))
    db.execute(delete(ShotCharacter).where(ShotCharacter.character_id == character_id))
    for model in (AssetImage, AssetImageGenerationJob):
        db.execute(model.__table__.update().where(model.asset_type == "character", model.asset_id == character_id).values(asset_type="prop"))
    db.delete(character)
    db.commit()
    db.refresh(prop)
    return prop


# ---------- Scenes ----------

@router.get("/projects/{project_id}/scenes", response_model=list[SceneRead])
def list_scenes(project_id: str, db: Session = Depends(get_db)):
    get_project_or_404(db, project_id)
    return ensure_project_asset_codes(db, project_id, "scene")


@router.post("/projects/{project_id}/scenes", response_model=SceneRead, status_code=201)
def create_scene(project_id: str, payload: SceneCreate, db: Session = Depends(get_db)):
    get_project_or_404(db, project_id)
    validate_locked_fields(SCENE_FIELD_ROOTS, payload.locked_fields)
    existing = ensure_project_asset_codes(db, project_id, "scene")
    data = payload.model_dump()
    data["environment"] = add_asset_identity(payload.environment, "SCENE", next_asset_code(existing, "SCENE", "environment"), payload.name)
    item = Scene(project_id=project_id, **data)
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def _get_scene(db: Session, scene_id: str) -> Scene:
    item = db.get(Scene, scene_id)
    if not item:
        raise ApiError(404, "SCENE_NOT_FOUND")
    return item


@router.get("/scenes/{scene_id}", response_model=SceneRead)
def read_scene(scene_id: str, db: Session = Depends(get_db)):
    return _get_scene(db, scene_id)


@router.patch("/scenes/{scene_id}", response_model=SceneRead)
def update_scene(scene_id: str, payload: SceneUpdate, db: Session = Depends(get_db)):
    item = _get_scene(db, scene_id)
    data = payload.model_dump(exclude={"force"}, exclude_unset=True)
    check_character_patch(item, data, payload.force)  # same dict-root locked-field check works on Scene too
    if "locked_fields" in data and data["locked_fields"] is not None:
        validate_locked_fields(SCENE_FIELD_ROOTS, data["locked_fields"])
    for k, v in data.items():
        if v is None:
            raise ApiError(422, "INVALID_CHANGE_FIELD", f"字段 {k} 不能为 null")
        setattr(item, k, v)
    db.commit()
    db.refresh(item)
    return item


@router.delete("/scenes/{scene_id}", status_code=204)
def delete_scene(scene_id: str, force: bool = Query(default=False), db: Session = Depends(get_db)):
    item = _get_scene(db, scene_id)
    ref_count = db.scalar(select(func.count(Shot.id)).where(Shot.scene_id == scene_id)) or 0
    if ref_count > 0 and not force:
        raise ApiError(409, "SCENE_IN_USE", details={"referenced_shots": ref_count, "hint": "解除镜头引用后重试，或传 ?force=true 将镜头场景置空"})
    db.execute(Shot.__table__.update().where(Shot.scene_id == scene_id).values(scene_id=None))
    db.delete(item)
    db.commit()
    return Response(status_code=204)


# ---------- Props ----------

@router.get("/projects/{project_id}/props", response_model=list[PropRead])
def list_props(project_id: str, db: Session = Depends(get_db)):
    get_project_or_404(db, project_id)
    return db.scalars(select(Prop).where(Prop.project_id == project_id).order_by(Prop.created_at, Prop.id)).all()


@router.post("/projects/{project_id}/props", response_model=PropRead, status_code=201)
def create_prop(project_id: str, payload: PropBase, db: Session = Depends(get_db)):
    get_project_or_404(db, project_id)
    codes = db.scalars(select(Prop.asset_code).where(Prop.project_id == project_id)).all()
    number = max((int(c.split("-")[-1]) for c in codes if c.startswith("PROP-") and c.split("-")[-1].isdigit()), default=0) + 1
    code = f"PROP-{number:03d}"
    design = dict(payload.design)
    if design.get("image_prompt_en"):
        design["image_prompt_en"] = f"Prop ID: {code}\nProp Name: {payload.name}\n\n{design['image_prompt_en']}"
    item = Prop(project_id=project_id, asset_code=code, **payload.model_dump(exclude={"design"}), design=design)
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def _get_prop(db: Session, prop_id: str) -> Prop:
    item = db.get(Prop, prop_id)
    if not item:
        raise ApiError(404, "PROP_NOT_FOUND")
    return item


@router.patch("/props/{prop_id}", response_model=PropRead)
def update_prop(prop_id: str, payload: PropUpdate, db: Session = Depends(get_db)):
    item = _get_prop(db, prop_id)
    for key, value in payload.model_dump(exclude_unset=True).items():
        if value is None:
            raise ApiError(422, "INVALID_CHANGE_FIELD", f"字段 {key} 不能为 null")
        setattr(item, key, value)
    db.commit()
    db.refresh(item)
    return item


@router.delete("/props/{prop_id}", status_code=204)
def delete_prop(prop_id: str, force: bool = Query(default=False), db: Session = Depends(get_db)):
    item = _get_prop(db, prop_id)
    from app.db.models import ShotProp
    count = db.scalar(select(func.count()).select_from(ShotProp).where(ShotProp.prop_id == prop_id)) or 0
    if count and not force:
        raise ApiError(409, "PROP_IN_USE", details={"referenced_shots": count})
    db.delete(item)
    db.commit()
    return Response(status_code=204)


# ---------- Consistency ----------

@router.post("/projects/{project_id}/consistency/check")
def consistency_check(project_id: str, payload: ConsistencyCheckRequest | None = None, db: Session = Depends(get_db)):
    get_project_or_404(db, project_id)
    shot_ids = payload.shot_ids if payload else None
    report = run_consistency_check(db, project_id, shot_ids)
    shots = list_project_shots(db, project_id)
    report["timeline_issues"] = timeline_issues(shots)
    return report


# ---------- Model Registry / Compatibility / Compiler ----------

@router.get("/model-versions")
def list_model_versions(db: Session = Depends(get_db)):
    ensure_seed_models(db)
    rows = db.scalars(select(ModelVersion).order_by(ModelVersion.provider, ModelVersion.model_key, ModelVersion.version_label)).all()
    rows = [model for model in rows if is_curated_model(model)]
    return {"items": [model_to_dict(m) for m in rows]}


@router.get("/model-versions/{model_version_id}")
def read_model_version(model_version_id: str, db: Session = Depends(get_db)):
    return model_to_dict(get_model_or_404(db, model_version_id))


def _load_shots_and_models(db: Session, shot_ids: list[str], model_version_ids: list[str]):
    shots = []
    for sid in dict.fromkeys(shot_ids):
        s = db.get(Shot, sid)
        if not s:
            raise ApiError(404, "SHOT_NOT_FOUND", details={"shot_id": sid})
        shots.append(s)
    models = [get_model_or_404(db, mid) for mid in dict.fromkeys(model_version_ids)]
    return shots, models


@router.post("/compatibility/check")
def compatibility_check(payload: CompatibilityCheckRequest, db: Session = Depends(get_db)):
    shots, models = _load_shots_and_models(db, payload.shot_ids, payload.model_version_ids)
    results = []
    for s in shots:
        char_ids = shot_character_ids(db, s.id)
        for m in models:
            results.append({
                "shot_id": s.id,
                "model_version_id": m.id,
                "verification_status": m.verification_status,
                "issues": check_compatibility(s, s.project.aspect_ratio if s.project else "16:9", m, len(char_ids)),
            })
    return {"results": results}


class TranslatePromptBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=12000)
    direction: str = Field(default="cn2en", pattern="^(cn2en|en2cn)$")
    purpose: str = Field(default="video", pattern="^(video|image)$")


@router.post("/prompts/translate")
def translate_prompt_route(payload: TranslatePromptBody):
    """Translate video or image prompts between Chinese and English."""
    from app.services.prompt_translate import (
        translate_image_prompt_to_chinese, translate_image_prompt_to_english,
        translate_to_chinese, translate_to_english,
    )
    if payload.purpose == "image":
        if payload.direction == "en2cn":
            return translate_image_prompt_to_chinese(payload.text)
        return translate_image_prompt_to_english(payload.text)
    if payload.direction == "en2cn":
        return translate_to_chinese(payload.text)
    return translate_to_english(payload.text)


@router.post("/prompts/compile")
def compile_prompts(payload: CompileRequest, db: Session = Depends(get_db)):
    shots, models = _load_shots_and_models(db, payload.shot_ids, payload.model_version_ids)
    items = []
    comp_results = []
    for s in shots:
        for m in models:
            item, issues = compile_prompt_for(db, s, m, payload.include_compatibility)
            items.append(item)
            comp_results.append({"shot_id": s.id, "model_version_id": m.id, "verification_status": m.verification_status, "issues": issues})
    db.commit()
    return {"items": items, "compatibility": comp_results}


@router.get("/projects/{project_id}/compiled-prompts")
def list_compiled_prompts(project_id: str, db: Session = Depends(get_db)):
    get_project_or_404(db, project_id)
    rows = db.scalars(
        select(CompiledPrompt).join(Shot, CompiledPrompt.shot_id == Shot.id)
        .where(Shot.project_id == project_id).order_by(CompiledPrompt.created_at.desc())
    ).all()
    return [
        {
            "id": r.id, "shot_id": r.shot_id, "model_version_id": r.model_version_id,
            "template_version": r.template_version, "positive_prompt": r.positive_prompt,
            "negative_prompt": r.negative_prompt, "warnings": r.warnings,
            "suggested_parameters": r.suggested_parameters, "created_at": r.created_at,
        }
        for r in rows
    ]


# ---------- Export / Import ----------

@router.get("/projects/{project_id}/export")
def export_project(
    project_id: str,
    format: str = Query(default="json", pattern="^(json|csv|md)$"),
    include_prompts: bool = Query(default=True),
    db: Session = Depends(get_db),
):
    project = get_project_or_404(db, project_id)
    bundle = build_export_bundle(db, project, include_prompts=include_prompts)
    safe_name = "".join(ch if ch not in '\\/:*?"<>|' else "_" for ch in project.name)
    if format == "json":
        content = json.dumps(bundle, ensure_ascii=False, indent=2)
        media_type = "application/json"
        filename = f"{safe_name}.json"
    elif format == "csv":
        content = render_csv(bundle)
        media_type = "text/csv; charset=utf-8"
        filename = f"{safe_name}.csv"
    else:
        content = render_markdown(bundle)
        media_type = "text/markdown; charset=utf-8"
        filename = f"{safe_name}.md"

    from urllib.parse import quote
    disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
    headers = {"Content-Disposition": disposition}
    if format == "csv":
        return Response(content=content.encode("utf-8"), media_type="text/csv", headers=headers)
    return Response(content=content.encode("utf-8-sig" if format == "md" else "utf-8"), media_type=media_type.split(";")[0], headers=headers)


class ImportBody(BaseModel):
    model_config = {}
    bundle: dict = Field(description="ExportBundle 1.x JSON 对象")


@router.post("/projects/import", status_code=201)
def import_project(payload: dict, include_prompts: bool = Query(default=False), db: Session = Depends(get_db)):
    if "bundle" in payload and isinstance(payload["bundle"], dict):
        payload = payload["bundle"]
    proj, stats = import_bundle(db, payload, include_prompts=include_prompts)
    return {"project": {"id": proj.id, "name": proj.name}, **stats}


# ---------- Storyboard Generation Jobs (T203 / T204 / T503) ----------

def job_to_dict(job: AIJob, include_result: bool = True) -> dict:
    d = {
        "id": job.id, "job_id": job.id, "project_id": job.project_id, "job_type": job.job_type,
        "status": job.status, "input_hash": job.input_hash, "attempts": job.attempts,
        "created_at": job.created_at, "started_at": job.started_at, "finished_at": job.finished_at,
        "error": ({"code": job.error_code, "message": job.error_message} if job.error_code else None),
    }
    if include_result and job.status == "succeeded" and job.result is not None:
        d["result"] = job.result
    return d


def _build_project_bible_context(db: Session, project_id: str) -> str:
    p = get_project_or_404(db, project_id)
    parts: list[str] = [f"画幅比例：{p.aspect_ratio}；项目类型：{p.project_type}"]
    chars = ensure_project_asset_codes(db, project_id, "character")
    if chars:
        c_lines = []
        for c in chars:
            lock_hint = f"（锁定不可更改：{'、'.join(c.locked_fields)}）" if c.locked_fields else ""
            asset_code = str((c.appearance or {}).get("asset_code") or "")
            app_txt = "，".join(f"{k}={v}" for k, v in (c.appearance or {}).items() if v and k not in {"asset_code", "image_prompt_en", "image_prompt_zh"})
            ward_txt = "，".join(f"{k}={v}" for k, v in (c.wardrobe or {}).items() if v)
            desc = "；".join(x for x in (c.description, app_txt, ward_txt) if x)
            c_lines.append(f"- [{asset_code}] 角色「{c.name}」：{desc}{lock_hint}")
        parts.append("角色设定（每镜头按资产编号引用角色；动作和状态只写本镜头独有变化）：\n" + "\n".join(c_lines))
    scenes = ensure_project_asset_codes(db, project_id, "scene")
    if scenes:
        s_lines = []
        for s in scenes:
            asset_code = str((s.environment or {}).get("asset_code") or "")
            env = "，".join(f"{k}={v}" for k, v in (s.environment or {}).items() if v and k not in {"asset_code", "image_prompt_en", "image_prompt_zh"})
            light = "，".join(f"{k}={v}" for k, v in (s.lighting or {}).items() if v)
            desc = "；".join(x for x in (s.location, s.description, env, light) if x)
            s_lines.append(f"- [{asset_code}] 场景（scene_label 优先命名为「{s.name}」）：{desc}")
        parts.append("场景设定（每镜头按资产编号引用场景，并保持空间布局和固定物件连续）：\n" + "\n".join(s_lines))
    props = db.scalars(select(Prop).where(Prop.project_id == project_id).order_by(Prop.asset_code)).all()
    if props:
        parts.append("道具设定（镜头使用 prop_names 关联实际出现的道具，保持固定设计）：\n" + "\n".join(
            f"- [{p.asset_code}] 道具「{p.name}」：{p.description}" for p in props
        ))
    return "\n".join(parts)


def run_storyboard_job(job_id: str, session_factory=None) -> None:
    """Execute a queued storyboard job. Only applies results to project after full validation succeeds.

    `preserve_existing=True`: stores draft in job.result only (user imports explicitly via /jobs/{id}/apply).
    `preserve_existing=False`: replaces project shots atomically at the end of a successful run.
    """
    factory = session_factory or SessionLocal
    with factory() as db:
        job = db.get(AIJob, job_id)
        if not job or job.status in ("succeeded", "cancelled", "failed"):
            return
        job.status = "running"
        job.started_at = datetime.now(UTC)
        job.attempts += 1
        db.commit()

        req = job.request_payload or {}
        script = db.get(ScriptRevision, req["script_revision_id"]) if req.get("script_revision_id") else db.scalars(
            select(ScriptRevision).where(ScriptRevision.project_id == job.project_id).order_by(ScriptRevision.revision_no.desc())
        ).first()
        if not script:
            job.status = "failed"
            job.error_code = "SCRIPT_NOT_FOUND"
            job.error_message = "项目中未找到可用剧本修订"
            job.finished_at = datetime.now(UTC)
            db.commit()
            return

        try:
            from app.adapters.llm import get_effective_llm_settings
            eff_llm = get_effective_llm_settings()
            provider = get_llm_provider(req.get("provider"))

            def _cancelled() -> bool:
                with factory() as check_db:
                    fresh = check_db.get(AIJob, job_id)
                    return bool(fresh and fresh.cancel_requested)

            draft = generate_storyboard_draft(
                provider, script.content, int(req.get("target_shot_count", 12)),
                timeout_s=float(eff_llm.get("timeout_s") or settings.llm_timeout_s), max_retries=int(settings.llm_max_retries),
                cancel_check=_cancelled, context=_build_project_bible_context(db, job.project_id),
            )
        except InterruptedError:
            job.status = "cancelled"
            job.finished_at = datetime.now(UTC)
            db.commit()
            return
        except LLMConfigError as exc:
            job.status = "failed"
            job.error_code = "PROVIDER_CONFIG_ERROR"
            job.error_message = redact_secret(str(exc))
            job.finished_at = datetime.now(UTC)
            db.commit()
            return
        except Exception as exc:
            job.status = "failed"
            job.error_code = "STORYBOARD_VALIDATION_FAILED"
            job.error_message = redact_secret(str(exc))[:1000]
            job.finished_at = datetime.now(UTC)
            db.commit()
            return

        # Re-check cancellation right before committing side effects.
        db.refresh(job)
        if job.cancel_requested or job.status == "cancelled":
            job.status = "cancelled"
            job.finished_at = datetime.now(UTC)
            db.commit()
            return

        preserve = bool(req.get("preserve_existing", True))
        applied_count = 0
        if not preserve:
            # Replace existing shots atomically (existing rows' cascades clean shot_characters/revisions/prompts).
            db.execute(delete(ShotReferenceImage).where(ShotReferenceImage.project_id == job.project_id))
            db.execute(delete(Shot).where(Shot.project_id == job.project_id))
            assets = ensure_draft_assets(db, job.project_id, draft, create=bool(req.get("auto_create_assets", True)))
            draft["asset_summary"] = assets["summary"]
            cursor_ms = 0
            for idx, s in enumerate(draft["shots"]):
                dur = int(s["duration_ms"])
                new_shot = Shot(
                    name=str(s.get("name") or shot_name_from_action(s["action"]))[:80],
                    project_id=job.project_id, order_index=idx, start_ms=cursor_ms,
                    duration_ms=dur, shot_size=s["shot_size"], camera_angle=s["camera_angle"],
                    camera_motion=s["camera_motion"], action=s["action"], narrative_purpose=s["narrative_purpose"],
                    director_notes="",
                )
                cursor_ms += dur
                db.add(new_shot)
                db.flush()
                bind_shot_to_assets(db, new_shot, s, assets)
                sync_adopted_images_to_shot(db, new_shot)
                record_shot_revision(db, new_shot, "storyboard_generate")
                applied_count += 1
            proj = get_project_or_404(db, job.project_id)
            proj.revision += 1

        draft["applied"] = not preserve
        draft["applied_shot_count"] = applied_count
        job.result = draft
        job.status = "succeeded"
        job.finished_at = datetime.now(UTC)
        db.commit()
        if not preserve:
            cleanup_orphan_files(db, job.project_id)


@router.post("/projects/{project_id}/storyboard-jobs", status_code=202)
def create_storyboard_job(
    project_id: str,
    payload: StoryboardJobCreate,
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=120),
):
    get_project_or_404(db, project_id)

    if payload.script_revision_id:
        sr = db.get(ScriptRevision, payload.script_revision_id)
        if not sr or sr.project_id != project_id:
            raise ApiError(404, "SCRIPT_NOT_FOUND", details={"script_revision_id": payload.script_revision_id})
        script_id = sr.id
    else:
        latest = db.scalars(select(ScriptRevision).where(ScriptRevision.project_id == project_id).order_by(ScriptRevision.revision_no.desc())).first()
        if not latest:
            raise ApiError(404, "SCRIPT_NOT_FOUND")
        script_id = latest.id

    body_dict = payload.model_dump() | {"script_revision_id": script_id}
    req_hash = "sha256:" + hashlib.sha256(json.dumps(body_dict, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()

    if idempotency_key:
        existing = db.scalar(select(AIJob).where(AIJob.project_id == project_id, AIJob.idempotency_key == idempotency_key))
        if existing:
            if existing.input_hash != req_hash:
                raise ApiError(409, "IDEMPOTENCY_CONFLICT", details={"job_id": existing.id})
            return JSONResponse(status_code=202, content=jsonable_job(existing))

    job = AIJob(
        project_id=project_id, job_type="storyboard_generate", status="queued",
        input_hash=req_hash, idempotency_key=idempotency_key,
        request_payload=body_dict,
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    if settings.storyboard_inline_jobs:
        factory = next(_session_factory_for(db))
        run_storyboard_job(job.id, factory)
        db.expire_all()
        job = db.get(AIJob, job.id)

    return JSONResponse(status_code=202, content=jsonable_job(job))


def _session_factory_for(db: Session):
    # Reuse the same engine as the request's session (works both in prod and per-test overridden DBs).
    from sqlalchemy.orm import sessionmaker
    bind = db.get_bind()
    factory = sessionmaker(bind=bind, autoflush=False, expire_on_commit=False)
    yield factory


def jsonable_job(job: AIJob) -> dict:
    def iso(v):
        return v.isoformat() if v else None
    return {
        "job_id": job.id, "id": job.id, "project_id": job.project_id, "job_type": job.job_type,
        "status": job.status, "input_hash": job.input_hash, "attempts": job.attempts,
        "created_at": iso(job.created_at), "started_at": iso(job.started_at), "finished_at": iso(job.finished_at),
        "result": job.result if (job.status == "succeeded" and job.result is not None) else None,
        "error": {"code": job.error_code, "message": job.error_message} if job.error_code else None,
    }


@router.get("/projects/{project_id}/jobs")
def list_project_jobs(project_id: str, db: Session = Depends(get_db)):
    get_project_or_404(db, project_id)
    rows = db.scalars(select(AIJob).where(AIJob.project_id == project_id).order_by(AIJob.created_at.desc()).limit(50)).all()
    return {"items": [job_to_dict(r) for r in rows]}


@router.get("/jobs/{job_id}")
def get_job(job_id: str, db: Session = Depends(get_db)):
    job = db.get(AIJob, job_id)
    if not job:
        raise ApiError(404, "JOB_NOT_FOUND")
    return job_to_dict(job)


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, db: Session = Depends(get_db)):
    job = db.get(AIJob, job_id)
    if not job:
        raise ApiError(404, "JOB_NOT_FOUND")
    if job.status == "queued":
        job.status = "cancelled"
        job.cancel_requested = 1
        job.finished_at = datetime.now(UTC)
    elif job.status == "running":
        job.cancel_requested = 1
    elif job.status == "cancelled":
        pass
    else:
        raise ApiError(409, "JOB_NOT_RUNNABLE", f"任务已处于终态 {job.status}，无法取消", details={"status": job.status})
    db.commit()
    db.refresh(job)
    return jsonable_job(job)


@router.post("/jobs/{job_id}/run")
def run_queued_job(job_id: str, db: Session = Depends(get_db)):
    job = db.get(AIJob, job_id)
    if not job:
        raise ApiError(404, "JOB_NOT_FOUND")
    if job.status != "queued":
        raise ApiError(409, "JOB_NOT_RUNNABLE", details={"status": job.status})
    factory = next(_session_factory_for(db))
    run_storyboard_job(job.id, factory)
    db.expire_all()
    return jsonable_job(db.get(AIJob, job_id))


@router.post("/jobs/{job_id}/apply", status_code=201)
def apply_job_draft(
    job_id: str,
    mode: str = Query(default="append", pattern="^(append|replace)$"),
    create_assets: bool = Query(default=True),
    db: Session = Depends(get_db),
):
    """User-confirmed import of a generated draft into project shots."""
    job = db.get(AIJob, job_id)
    if not job:
        raise ApiError(404, "JOB_NOT_FOUND")
    if job.status != "succeeded" or not job.result:
        raise ApiError(409, "JOB_NOT_RUNNABLE", "只有成功的任务结果可以导入", details={"status": job.status})
    draft_shots = job.result.get("shots") or []
    if not draft_shots:
        raise ApiError(422, "VALIDATION_ERROR", "草稿中没有镜头")

    if mode == "replace":
        existing = list_project_shots(db, job.project_id)
        for s in existing:
            db.delete(s)
        db.flush()
    else:
        existing = list_project_shots(db, job.project_id)

    assets = ensure_draft_assets(db, job.project_id, job.result, create=create_assets)
    created = []
    base_order = len(list_project_shots(db, job.project_id))
    cursor_ms = sum(s.duration_ms for s in list_project_shots(db, job.project_id)) if mode == "append" else 0
    for offset, s in enumerate(draft_shots):
        order = base_order + offset
        dur = int(s.get("duration_ms", 5000))
        ns = Shot(
            name=str(s.get("name") or shot_name_from_action(s["action"]))[:80],
            project_id=job.project_id, order_index=order, start_ms=cursor_ms, duration_ms=dur,
            shot_size=s.get("shot_size", "medium"), camera_angle=s.get("camera_angle", "eye_level"),
            camera_motion=s.get("camera_motion", "static"), action=s["action"], narrative_purpose=s.get("narrative_purpose", ""),
            director_notes="",
        )
        cursor_ms += dur
        db.add(ns)
        db.flush()
        bind_shot_to_assets(db, ns, s, assets)
        sync_adopted_images_to_shot(db, ns)
        record_shot_revision(db, ns, f"job_{job.id[:8]}")
        created.append(shot_to_dict(db, ns))
    get_project_or_404(db, job.project_id).revision += 1
    db.commit()
    if mode == "replace":
        cleanup_orphan_files(db, job.project_id)
    return {"created_count": len(created), "mode": mode, "shots": created, "assets": assets["summary"]}


@router.post("/jobs/{job_id}/assets")
def backfill_job_assets(job_id: str, db: Session = Depends(get_db)):
    """Create missing Character/Scene cards from a succeeded draft and bind already-imported shots
    (matched by identical action text). Never modifies existing cards or overrides existing bindings."""
    job = db.get(AIJob, job_id)
    if not job:
        raise ApiError(404, "JOB_NOT_FOUND")
    if job.status != "succeeded" or not job.result:
        raise ApiError(409, "JOB_NOT_RUNNABLE", "只有成功的任务结果可以补建角色与场景", details={"status": job.status})
    assets = ensure_draft_assets(db, job.project_id, job.result, create=True)
    draft_by_action: dict[str, dict] = {}
    for ds in job.result.get("shots") or []:
        key = str(ds.get("action") or "").strip()
        if key and key not in draft_by_action:
            draft_by_action[key] = ds
    bound = 0
    for shot in list_project_shots(db, job.project_id):
        ds = draft_by_action.get((shot.action or "").strip())
        if not ds:
            continue
        before = (shot.scene_id, tuple(shot_character_ids(db, shot.id)), tuple(shot_prop_ids(db, shot.id)))
        bind_shot_to_assets(db, shot, ds, assets, only_missing=True)
        if (shot.scene_id, tuple(shot_character_ids(db, shot.id)), tuple(shot_prop_ids(db, shot.id))) != before:
            sync_adopted_images_to_shot(db, shot)
            bound += 1
    if bound or any(assets["summary"][k] for k in ("created_characters", "created_scenes", "created_props")):
        get_project_or_404(db, job.project_id).revision += 1
    db.commit()
    return {"bound_shot_count": bound, "assets": assets["summary"]}


class ScriptAssetsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = ""
    input_type: str = "script"


@router.post("/projects/{project_id}/script-assets")
def generate_script_assets(project_id: str, payload: ScriptAssetsBody, db: Session = Depends(get_db)):
    """Auto-generate Character / Scene cards from the script (before storyboard generation).

    Reuses existing cards by name via ensure_draft_assets (never overwrites manual card text).
    Refuses to invent cards when no real OpenAI-compatible LLM is configured.
    """
    from app.services.script_assets import extract_assets_from_script

    get_project_or_404(db, project_id)
    content = payload.content.strip()
    if not content:
        latest = db.scalars(select(ScriptRevision).where(ScriptRevision.project_id == project_id).order_by(ScriptRevision.revision_no.desc())).first()
        content = (latest.content or "").strip() if latest else ""
    if not content:
        raise ApiError(422, "VALIDATION_ERROR", "请先填写故事 / 歌词，再自动生成角色和场景")
    existing: list[str] = []
    for c in db.scalars(select(Character).where(Character.project_id == project_id).order_by(Character.name)).all():
        existing.append(f"角色「{c.name}」：{(c.description or '')[:120]}")
    for s in db.scalars(select(Scene).where(Scene.project_id == project_id).order_by(Scene.name)).all():
        existing.append(f"场景「{s.name}」：{(s.location or s.description or '')[:120]}")
    for p in db.scalars(select(Prop).where(Prop.project_id == project_id).order_by(Prop.name)).all():
        existing.append(f"道具 [{p.asset_code}]「{p.name}」：{(p.description or '')[:120]}")
    try:
        draft = extract_assets_from_script(content, existing_context="\n".join(existing))
    except LLMConfigError as exc:
        raise ApiError(400, "LLM_NOT_CONFIGURED", str(exc)) from exc
    except Exception as exc:
        raise ApiError(502, "ASSET_GENERATION_FAILED", str(exc)[:300]) from exc
    assets = ensure_draft_assets(db, project_id, draft, create=True)
    summary = assets["summary"]
    if summary["created_characters"] or summary["created_scenes"] or summary["created_props"]:
        get_project_or_404(db, project_id).revision += 1
    db.commit()
    return {"ok": True, "assets": summary, "characters": draft["characters"], "scenes": draft["scenes"], "props": draft.get("props", [])}


# ---------- Model Capability Evidence (T402) ----------

def evidence_to_dict(e: ModelCapabilityEvidence) -> dict:
    return {
        "id": e.id, "model_version_id": e.model_version_id, "capability_key": e.capability_key,
        "source_url": e.source_url, "source_type": e.source_type,
        "checked_at": e.checked_at.isoformat() if e.checked_at else None, "notes": e.notes,
    }


@router.get("/model-versions/{model_version_id}/evidence")
def list_model_evidence(model_version_id: str, db: Session = Depends(get_db)):
    get_model_or_404(db, model_version_id)
    rows = db.scalars(select(ModelCapabilityEvidence).where(ModelCapabilityEvidence.model_version_id == model_version_id).order_by(ModelCapabilityEvidence.checked_at.desc())).all()
    return {"items": [evidence_to_dict(r) for r in rows]}


@router.post("/model-versions/{model_version_id}/evidence", status_code=201)
def create_model_evidence(model_version_id: str, payload: EvidenceCreate, db: Session = Depends(get_db)):
    get_model_or_404(db, model_version_id)
    if not (payload.source_url.startswith("https://") or payload.source_url.startswith("http://")):
        raise ApiError(422, "VALIDATION_ERROR", "source_url 必须是 http(s) 链接")
    row = ModelCapabilityEvidence(
        model_version_id=model_version_id, capability_key=payload.capability_key,
        source_url=payload.source_url, source_type=payload.source_type, notes=payload.notes,
        checked_at=datetime.now(UTC),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return evidence_to_dict(row)



