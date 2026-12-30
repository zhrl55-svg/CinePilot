"""Character/Scene locked fields and rule-based consistency checks (F005, T301-T303)."""
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.db.models import Character, Scene, Shot, ShotCharacter

CHARACTER_FIELD_ROOTS = {"name", "description", "appearance", "wardrobe"}
SCENE_FIELD_ROOTS = {"name", "location", "description", "environment", "lighting"}

# Keywords mapping camera/lighting/weather tokens to rules so locked scene properties conflict visibly.
CONFLICT_RULES = {
    "lighting.style": {
        "moonlit": ["bright sunlight", "正午阳光", "烈日", "阳光明媚", "sunlit", "golden hour", "黄昏夕阳"],
        "sunlit": ["moonlit", "月光", "月色", "midnight", "深夜"],
        "night": ["bright sunlight", "正午阳光", "阳光普照", "daylight"],
        "daylight": ["moonlit", "月光", "漆黑", "深夜"],
    },
    "environment.weather": {
        "clear": ["大雨", "暴雨", "rainstorm", "heavy rain", "暴雪", "下雪", "下雪天"],
        "rainy": ["晴朗", "晴空万里", "clear sky"],
        "snowy": ["暴雨", "炎热"],
    },
    "appearance.hair": {},
}


def _get_nested(data: dict, dotted: str) -> Any:
    cur: Any = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def validate_locked_fields(roots: set[str], locked: list[str]) -> None:
    for field in locked:
        root = field.split(".")[0]
        if root not in roots or field.startswith(".") or field.endswith("."):
            raise ApiError(422, "INVALID_LOCKED_FIELD", details={"field": field, "allowed_roots": sorted(roots)})


def check_character_patch(entity: Character, patch: dict, force: bool) -> list[str]:
    changed_locked = []
    for field in entity.locked_fields or []:
        root = field.split(".")[0]
        if root not in patch or patch[root] is None:
            continue
        old_val = getattr(entity, root)
        new_val = patch[root]
        if field == root and new_val != old_val:
            changed_locked.append(field)
        elif field.startswith(root + ".") and isinstance(old_val, dict) and isinstance(new_val, dict):
            sub = field[len(root) + 1:]
            if _get_nested(new_val, sub) != _get_nested(old_val, sub):
                changed_locked.append(field)
    if changed_locked and not force:
        raise ApiError(409, "LOCKED_FIELD_CONFLICT", "修改涉及已锁定属性；如确需修改请显式设置 force=true", details={"locked_fields": changed_locked})
    return changed_locked


def run_consistency_check(db: Session, project_id: str, shot_ids: list[str] | None = None) -> dict:
    shots_q = select(Shot).where(Shot.project_id == project_id).order_by(Shot.order_index)
    if shot_ids is not None:
        shots_q = shots_q.where(Shot.id.in_(shot_ids))
    shots = list(db.scalars(shots_q).all())

    characters = {c.id: c for c in db.scalars(select(Character).where(Character.project_id == project_id)).all()}
    scenes = {s.id: s for s in db.scalars(select(Scene).where(Scene.project_id == project_id)).all()}

    results = []
    for shot in shots:
        issues: list[dict] = []
        scene = scenes.get(shot.scene_id) if shot.scene_id else None
        if shot.scene_id and not scene:
            issues.append({
                "severity": "error", "code": "SCENE_REFERENCE_MISSING", "field": "scene_id",
                "expected": "存在的场景ID", "actual": shot.scene_id,
                "explanation": "镜头引用的场景不存在", "proposed_action": "重新选择有效场景",
            })

        sc_rows = db.execute(select(ShotCharacter.character_id).where(ShotCharacter.shot_id == shot.id)).scalars().all()
        shot_chars = [characters[cid] for cid in sc_rows if cid in characters]
        haystack = " ".join([shot.action or "", shot.director_notes or "", shot.narrative_purpose or ""]).lower()

        for ch in shot_chars:
            for field in ch.locked_fields or []:
                value = _get_nested({"appearance": ch.appearance, "wardrobe": ch.wardrobe, "description": ch.description, "name": ch.name}, field)
                if field == "wardrobe.top" and value:
                    conflict_terms = _wardrobe_conflicts(str(value))
                    hits = [t for t in conflict_terms if t in haystack]
                    if hits:
                        issues.append({
                            "severity": "warning", "code": "LOCKED_WARDROBE_CONFLICT", "field": field,
                            "expected": value, "actual": "、".join(hits),
                            "explanation": f"角色「{ch.name}」已锁定服装属性 {field}={value}，镜头文本出现冲突元素",
                            "proposed_action": "修改镜头描述以符合角色锁定服装，或先确认并解锁角色属性",
                        })
                # Generic locked key presence check: if shot explicitly contradicts a locked value via opposite token.
                rules = CONFLICT_RULES.get(field, {})
                if isinstance(value, str) and value in rules:
                    hits = [t for t in rules[value] if t.lower() in haystack]
                    if hits:
                        issues.append({
                            "severity": "warning", "code": "LOCKED_ATTRIBUTE_CONFLICT", "field": field,
                            "expected": value, "actual": "、".join(hits),
                            "explanation": f"角色「{ch.name}」锁定属性 {field}={value} 与镜头文本冲突",
                            "proposed_action": "调整镜头文本使其符合角色卡设定",
                        })

        if scene:
            for field in scene.locked_fields or []:
                value = _get_nested({
                    "location": scene.location, "environment": scene.environment,
                    "lighting": scene.lighting, "description": scene.description, "name": scene.name,
                }, field)
                rules = CONFLICT_RULES.get(field, {})
                if isinstance(value, str) and value in rules:
                    hits = [t for t in rules[value] if t.lower() in haystack]
                    if hits:
                        issues.append({
                            "severity": "warning", "code": "LOCKED_SCENE_CONFLICT", "field": field,
                            "expected": value, "actual": "、".join(hits),
                            "explanation": f"场景「{scene.name}」锁定属性 {field}={value} 与镜头文本冲突",
                            "proposed_action": "调整镜头光线/天气/时间描述，或修改场景锁定设定",
                        })

        results.append({
            "shot_id": shot.id,
            "order_index": shot.order_index,
            "action": shot.action,
            "character_ids": [c.id for c in shot_chars],
            "scene_id": shot.scene_id,
            "issues": issues,
            "ok": not any(i["severity"] == "error" for i in issues),
        })

    total_issues = sum(len(r["issues"]) for r in results)
    return {"project_id": project_id, "shot_count": len(results), "issue_count": total_issues, "results": results}


def _wardrobe_conflicts(locked_value: str) -> list[str]:
    v = locked_value.lower()
    pairs = [
        (["white", "白"], ["black", "黑色", "黑衣", "黑裙", "黑西装"]),
        (["black", "黑"], ["white", "白色", "白衣", "白裙", "白衬衫"]),
        (["red", "红"], ["blue", "蓝裙", "蓝衣", "蓝色上衣"]),
    ]
    for a_group, b_group in pairs:
        if any(a in v for a in a_group):
            return b_group
    return []
