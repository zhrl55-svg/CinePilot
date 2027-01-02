"""Auto-create / reuse Character & Scene cards from a storyboard draft and bind shots to them.

Rules:
- Existing cards are matched by name (exact or containment, >= 2 chars) and are never modified.
- Only missing cards are created, so re-importing the same draft never duplicates cards.
- English descriptions from the planner are stored under the `en` key of appearance / wardrobe /
  environment / lighting so prompt compilation can inject them into English video prompts.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Character, Prop, Scene, Shot
from app.services.asset_codes import add_asset_identity, ensure_project_asset_codes, next_asset_code
from app.services.storyboard import set_shot_characters, set_shot_props, shot_character_ids, shot_prop_ids

AUTO_CHAR_NOTE = "由 AI 分镜根据剧本自动识别的角色（建议补充外貌与服装设定并锁定关键属性）"


def _names_match(a: str, b: str) -> bool:
    a, b = (a or "").strip(), (b or "").strip()
    if not a or not b:
        return False
    return a == b or (len(a) >= 2 and a in b) or (len(b) >= 2 and b in a)


def _scene_name_from(sc: dict) -> str:
    name = str(sc.get("name") or "").strip()
    if name:
        return name[:40]
    summary = str(sc.get("summary") or "").strip()
    if summary:
        first = re.split(r"[，,。；;！!？?：:]", summary)[0].strip()
        return (first or summary)[:16]
    return str(sc.get("scene_label") or "").strip()[:40]


def _find_scene(project_scenes: list[Scene], name: str, location: str) -> Scene | None:
    for sc in project_scenes:
        if _names_match(name, sc.name) or (location and _names_match(location, sc.location or "")):
            return sc
    return None


def _find_character(project_chars: list[Character], name: str) -> Character | None:
    for ch in project_chars:
        if _names_match(name, ch.name):
            return ch
    return None


def ensure_draft_assets(db: Session, project_id: str, draft: dict, *, create: bool = True) -> dict[str, Any]:
    """Return {"scene_map": {scene_label: Scene}, "char_map": {name: Character}, "summary": {...}}."""
    project_scenes = ensure_project_asset_codes(db, project_id, "scene")
    project_chars = ensure_project_asset_codes(db, project_id, "character")
    summary: dict[str, list[str]] = {"created_characters": [], "reused_characters": [], "created_scenes": [], "reused_scenes": [], "created_props": [], "reused_props": []}

    # ---- Scenes ----
    scene_map: dict[str, Scene] = {}
    for sc in draft.get("scenes") or []:
        if not isinstance(sc, dict):
            continue
        label = str(sc.get("scene_label") or "").strip()
        name = _scene_name_from(sc)
        if not name:
            continue
        location = str(sc.get("location") or "").strip()
        found = _find_scene(project_scenes, name, location)
        if found:
            if found.name not in summary["reused_scenes"] and found.name not in summary["created_scenes"]:
                summary["reused_scenes"].append(found.name)
        elif create:
            env_en = str(sc.get("environment_en") or "").strip()
            light_en = str(sc.get("lighting_en") or "").strip()
            environment = add_asset_identity(
                {**({"en": env_en} if env_en else {}), **({"image_prompt_en": str(sc.get("image_prompt_en") or "").strip()} if str(sc.get("image_prompt_en") or "").strip() else {})},
                "SCENE", next_asset_code(project_scenes, "SCENE", "environment"), name,
            )
            found = Scene(
                project_id=project_id, name=name, location=location[:200],
                description=str(sc.get("summary") or "").strip()[:2000],
                environment=environment,
                lighting={"en": light_en} if light_en else {},
                locked_fields=[],
            )
            db.add(found)
            db.flush()
            project_scenes.append(found)
            summary["created_scenes"].append(name)
        if found and label:
            scene_map[label] = found

    # ---- Characters: declared characters first, then any extra names referenced by shots ----
    declared: list[dict] = [c for c in (draft.get("characters") or []) if isinstance(c, dict) and str(c.get("name") or "").strip()]
    declared_names = {str(c["name"]).strip() for c in declared}
    for s in draft.get("shots") or []:
        for nm in s.get("character_names") or []:
            nm = str(nm).strip()
            if nm and nm not in declared_names and not any(_names_match(nm, d) for d in declared_names):
                declared.append({"name": nm})
                declared_names.add(nm)

    char_map: dict[str, Character] = {}
    for c in declared:
        name = str(c["name"]).strip()[:80]
        found = _find_character(project_chars, name)
        if found:
            if found.name not in summary["reused_characters"] and found.name not in summary["created_characters"]:
                summary["reused_characters"].append(found.name)
        elif create:
            app_en = str(c.get("appearance_en") or "").strip()
            ward_en = str(c.get("wardrobe_en") or "").strip()
            appearance = add_asset_identity(
                {**({"en": app_en} if app_en else {}), **({"image_prompt_en": str(c.get("image_prompt_en") or "").strip()} if str(c.get("image_prompt_en") or "").strip() else {})},
                "CHAR", next_asset_code(project_chars, "CHAR", "appearance"), name,
            )
            found = Character(
                project_id=project_id, name=name,
                description=(str(c.get("description") or "").strip() or AUTO_CHAR_NOTE)[:2000],
                appearance=appearance,
                wardrobe={"en": ward_en} if ward_en else {},
                locked_fields=[],
            )
            db.add(found)
            db.flush()
            project_chars.append(found)
            summary["created_characters"].append(name)
        if found:
            char_map[name] = found

    # Props have their own identities and can appear in multiple shots.
    project_props = list(db.scalars(select(Prop).where(Prop.project_id == project_id)).all())
    prop_map: dict[str, Prop] = {}
    prop_defs = [p for p in (draft.get("props") or []) if isinstance(p, dict) and str(p.get("name") or "").strip()]
    for shot_data in draft.get("shots") or []:
        for name in shot_data.get("prop_names") or []:
            if str(name).strip() and not any(_names_match(str(name), str(p.get("name") or "")) for p in prop_defs):
                prop_defs.append({"name": str(name)})
    next_number = max((int(p.asset_code.split("-")[-1]) for p in project_props if p.asset_code.split("-")[-1].isdigit()), default=0) + 1
    for data in prop_defs:
        name = str(data["name"]).strip()[:80]
        prop = next((p for p in project_props if _names_match(name, p.name)), None)
        if prop:
            if prop.name not in summary["created_props"] and prop.name not in summary["reused_props"]:
                summary["reused_props"].append(prop.name)
        elif create:
            code = f"PROP-{next_number:03d}"
            next_number += 1
            prompt = str(data.get("image_prompt_en") or "").strip()[:2400]
            prop = Prop(project_id=project_id, asset_code=code, name=name,
                        description=str(data.get("description") or "")[:2000],
                        design={"image_prompt_en": f"Prop ID: {code}\nProp Name: {name}\n\n{prompt}"} if prompt else {})
            db.add(prop)
            db.flush()
            project_props.append(prop)
            summary["created_props"].append(name)
        if prop:
            prop_map[name] = prop
    return {"scene_map": scene_map, "char_map": char_map, "project_chars": project_chars,
            "prop_map": prop_map, "summary": summary}


def bind_shot_to_assets(db: Session, shot: Shot, draft_shot: dict, assets: dict, *, only_missing: bool = False) -> None:
    label = str(draft_shot.get("scene_label") or "").strip()
    scene = assets["scene_map"].get(label)
    if scene and (not only_missing or not shot.scene_id):
        shot.scene_id = scene.id

    cids: list[str] = []
    for nm in draft_shot.get("character_names") or []:
        nm = str(nm).strip()
        ch = assets["char_map"].get(nm) or _find_character(assets["project_chars"], nm)
        if ch and ch.id not in cids:
            cids.append(ch.id)
    if cids and (not only_missing or not shot_character_ids(db, shot.id)):
        set_shot_characters(db, shot, cids)
    pids = []
    for name in draft_shot.get("prop_names") or []:
        prop = assets.get("prop_map", {}).get(str(name).strip())
        if prop and prop.id not in pids:
            pids.append(prop.id)
    if pids and (not only_missing or not shot_prop_ids(db, shot.id)):
        set_shot_props(db, shot, pids)
