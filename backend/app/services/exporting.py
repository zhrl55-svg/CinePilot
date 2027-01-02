"""ExportBundle v1.0.0 JSON/CSV/Markdown export and JSON round-trip import."""
import csv
import io
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Character, CompiledPrompt, ModelVersion, Project, Prop, Scene, ScriptRevision, Shot
from app.services.storyboard import list_project_shots, shot_character_ids, shot_prop_ids
from app.services.shot_names import shot_name_from_action


def safe_csv_cell(value: Any) -> str:
    s = "" if value is None else str(value)
    if s.startswith(("=", "+", "-", "@")):
        return "'" + s
    return s


def _dt(v: datetime | None) -> str | None:
    if v is None:
        return None
    if v.tzinfo is None:
        v = v.replace(tzinfo=UTC)
    return v.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _char_dict(c: Character) -> dict:
    return {
        "id": c.id, "project_id": c.project_id, "name": c.name, "description": c.description,
        "appearance": c.appearance or {}, "wardrobe": c.wardrobe or {}, "locked_fields": c.locked_fields or [],
        "created_at": _dt(c.created_at), "updated_at": _dt(c.updated_at),
    }


def _scene_dict(s: Scene) -> dict:
    return {
        "id": s.id, "project_id": s.project_id, "name": s.name, "location": s.location,
        "description": s.description, "environment": s.environment or {}, "lighting": s.lighting or {},
        "locked_fields": s.locked_fields or [], "created_at": _dt(s.created_at), "updated_at": _dt(s.updated_at),
    }


def _shot_dict(db: Session, s: Shot) -> dict:
    return {
        "id": s.id, "name": s.name, "project_id": s.project_id, "scene_id": s.scene_id,
        "character_ids": shot_character_ids(db, s.id), "order_index": s.order_index,
        "prop_ids": shot_prop_ids(db, s.id),
        "start_ms": s.start_ms, "duration_ms": s.duration_ms, "shot_size": s.shot_size,
        "camera_angle": s.camera_angle, "camera_motion": s.camera_motion, "action": s.action,
        "narrative_purpose": s.narrative_purpose, "director_notes": s.director_notes, "version": s.version,
    }


def _model_dict(m: ModelVersion) -> dict:
    return {
        "id": m.id, "provider": m.provider, "model_key": m.model_key, "version_label": m.version_label,
        "support_level": m.support_level, "verification_status": m.verification_status,
        "verified_at": _dt(m.verified_at), "documentation_url": m.documentation_url,
        "capabilities": m.capabilities or {}, "constraints": m.constraints or {},
    }


def build_export_bundle(db: Session, project: Project, include_prompts: bool = True) -> dict:
    scripts = list(db.scalars(select(ScriptRevision).where(ScriptRevision.project_id == project.id).order_by(ScriptRevision.revision_no)).all())
    chars = list(db.scalars(select(Character).where(Character.project_id == project.id).order_by(Character.created_at)).all())
    scenes = list(db.scalars(select(Scene).where(Scene.project_id == project.id).order_by(Scene.created_at)).all())
    props = list(db.scalars(select(Prop).where(Prop.project_id == project.id).order_by(Prop.created_at)).all())
    shots = list_project_shots(db, project.id)
    shot_ids = [s.id for s in shots]

    compiled_rows = []
    if include_prompts and shot_ids:
        compiled_rows = list(db.scalars(select(CompiledPrompt).where(CompiledPrompt.shot_id.in_(shot_ids)).order_by(CompiledPrompt.created_at)).all())
    model_ids = {c.model_version_id for c in compiled_rows}
    models = list(db.scalars(select(ModelVersion).where(ModelVersion.id.in_(model_ids))).all()) if model_ids else []

    compiled_json = []
    for c in compiled_rows:
        compiled_json.append({
            "id": c.id, "shot_id": c.shot_id, "model_version_id": c.model_version_id,
            "template_version": c.template_version, "shot_snapshot": c.shot_snapshot,
            "positive_prompt": c.positive_prompt, "negative_prompt": c.negative_prompt,
            "required_assets": c.required_assets, "suggested_parameters": c.suggested_parameters,
            "warnings": c.warnings, "created_at": _dt(c.created_at),
        })

    return {
        "schema_version": "1.0.0",
        "exported_at": _dt(datetime.now(UTC)),
        "project": {
            "id": project.id, "name": project.name, "project_type": project.project_type,
            "aspect_ratio": project.aspect_ratio, "target_duration_ms": project.target_duration_ms,
            "language": project.language, "status": project.status, "revision": project.revision,
            "created_at": _dt(project.created_at), "updated_at": _dt(project.updated_at),
        },
        "script_revisions": [
            {"id": r.id, "revision_no": r.revision_no, "input_type": r.input_type, "content": r.content, "created_at": _dt(r.created_at)}
            for r in scripts
        ],
        "characters": [_char_dict(c) for c in chars],
        "scenes": [_scene_dict(s) for s in scenes],
        "props": [{"id": p.id, "asset_code": p.asset_code, "name": p.name, "category": p.category,
                   "description": p.description, "design": p.design or {}, "locked_fields": p.locked_fields or []} for p in props],
        "shots": [_shot_dict(db, s) for s in shots],
        "compiled_prompts": compiled_json,
        "model_versions": [_model_dict(m) for m in models],
    }


def render_csv(bundle: dict) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["order_index", "shot_id", "start_ms", "duration_ms", "shot_size", "camera_angle", "camera_motion", "scene_name", "characters", "props", "action", "narrative_purpose", "director_notes"])
    chars_by_id = {c["id"]: c["name"] for c in bundle["characters"]}
    scenes_by_id = {s["id"]: s["name"] for s in bundle["scenes"]}
    props_by_id = {p["id"]: p["name"] for p in bundle.get("props", [])}
    for s in bundle["shots"]:
        writer.writerow([safe_csv_cell(v) for v in [
            s["order_index"], s["id"], s["start_ms"], s["duration_ms"], s["shot_size"],
            s["camera_angle"], s["camera_motion"], scenes_by_id.get(s["scene_id"], ""),
            " / ".join(chars_by_id.get(cid, cid) for cid in s["character_ids"]),
            " / ".join(props_by_id.get(pid, pid) for pid in s.get("prop_ids", [])),
            s["action"], s["narrative_purpose"], s["director_notes"],
        ]])
    return "﻿" + buf.getvalue()


def render_markdown(bundle: dict) -> str:
    p = bundle["project"]
    lines = [
        f"# {p['name']} — 制作包", "",
        f"- Schema 版本：`{bundle['schema_version']}`", f"- 导出时间：{bundle['exported_at']}",
        f"- 类型：{p['project_type']}　画幅：{p['aspect_ratio']}　目标时长：{p['target_duration_ms'] / 1000:g} 秒", "",
        "## 最新剧本", "",
    ]
    if bundle["script_revisions"]:
        latest = bundle["script_revisions"][-1]
        lines.append(f"> 修订 #{latest['revision_no']}（{latest['input_type']}）\n\n{latest['content']}")
    else:
        lines.append("（无剧本）")

    lines.extend(["", "## 角色设定", ""])
    for c in bundle["characters"]:
        lock = "、".join(c["locked_fields"]) or "无"
        lines.append(f"- **{c['name']}**：{c['description']}（锁定：{lock}）")

    lines.extend(["", "## 场景设定", ""])
    for s in bundle["scenes"]:
        lines.append(f"- **{s['name']}**（{s['location']}）：{s['description']}（锁定：{'、'.join(s['locked_fields']) or '无'}）")

    lines.extend(["", "## 道具设定", ""])
    for p in bundle.get("props", []):
        lines.append(f"- **{p['asset_code']} · {p['name']}**：{p['description']}")

    scenes_by_id = {s["id"]: s["name"] for s in bundle["scenes"]}
    chars_by_id = {c["id"]: c["name"] for c in bundle["characters"]}
    props_by_id = {p["id"]: p["name"] for p in bundle.get("props", [])}
    lines.extend(["", "## 分镜表", ""])
    for s in bundle["shots"]:
        lines.extend([
            f"### S{s['order_index'] + 1:03d}（{s['start_ms'] / 1000:g}s 起，时长 {s['duration_ms'] / 1000:g}s）",
            f"- 动作：{s['action']}",
            f"- 景别/机位/运镜：{s['shot_size']} / {s['camera_angle']} / {s['camera_motion']}",
            f"- 场景：{scenes_by_id.get(s['scene_id'], '未指定')}　角色：{'、'.join(chars_by_id.get(cid, cid) for cid in s['character_ids']) or '无'}",
            f"- 道具：{'、'.join(props_by_id.get(pid, pid) for pid in s.get('prop_ids', [])) or '无'}",
            f"- 叙事目的：{s['narrative_purpose']}　导演备注：{s['director_notes']}", "",
        ])

    if bundle["model_versions"] or bundle["compiled_prompts"]:
        lines.extend(["## 模型编译提示词快照", ""])
        models_by_id = {m["id"]: m for m in bundle["model_versions"]}
        for cp in bundle["compiled_prompts"]:
            m = models_by_id.get(cp["model_version_id"], {})
            label = f"{m.get('provider', '?')}/{m.get('model_key', '?')} ({m.get('version_label', '?')})"
            vstatus = m.get("verification_status", "unknown")
            lines.append(f"- Shot `{cp['shot_id'][:8]}` → `{label}`【验证状态：{vstatus}，模板 {cp['template_version']}】")
            lines.append(f"  - Prompt: {cp['positive_prompt']}")
            for w in cp["warnings"]:
                lines.append(f"  - ⚠ {w}")
    return "\n".join(lines)


def import_bundle(db: Session, payload: dict, include_prompts: bool = False) -> tuple[Project, dict]:
    """Round-trip import. Never overwrites an existing project: always creates a new project (or imports into specified empty-compatible project only via new project)."""
    schema_version = payload.get("schema_version")
    if not schema_version or not str(schema_version).startswith("1."):
        from app.api.errors import ApiError
        raise ApiError(422, "UNSUPPORTED_SCHEMA_VERSION", "不支持的 schema_version，当前支持 1.x", details={"schema_version": schema_version})

    pdata = payload.get("project") or {}
    proj = Project(
        name=(pdata.get("name") or "导入的项目")[:80] + "（导入）",
        project_type=pdata.get("project_type", "music_video") if pdata.get("project_type") in ("music_video", "advertisement", "short_film") else "music_video",
        aspect_ratio=pdata.get("aspect_ratio", "16:9") if pdata.get("aspect_ratio") in ("16:9", "9:16", "1:1") else "16:9",
        target_duration_ms=pdata.get("target_duration_ms", 30000) if 1000 <= pdata.get("target_duration_ms", 30000) <= 3600000 else 30000,
        language=pdata.get("language", "zh-CN"),
        status="draft",
    )
    db.add(proj)
    db.flush()

    for r in payload.get("script_revisions", []):
        content = (r.get("content") or "").strip()
        if content:
            db.add(ScriptRevision(
                project_id=proj.id, revision_no=int(r.get("revision_no", 1)),
                input_type=r.get("input_type", "script") if r.get("input_type") in ("lyrics", "script", "advertisement", "custom") else "script",
                content=content[:100000],
            ))

    char_map: dict[str, Character] = {}
    for c in payload.get("characters", []):
        new_c = Character(
            project_id=proj.id, name=c.get("name", "未命名角色")[:80], description=c.get("description", ""),
            appearance=c.get("appearance") or {}, wardrobe=c.get("wardrobe") or {}, locked_fields=c.get("locked_fields") or [],
        )
        db.add(new_c)
        db.flush()
        char_map[c.get("id", "")] = new_c

    scene_map: dict[str, Scene] = {}
    for s in payload.get("scenes", []):
        new_s = Scene(
            project_id=proj.id, name=s.get("name", "未命名场景")[:80], location=s.get("location", ""),
            description=s.get("description", ""), environment=s.get("environment") or {},
            lighting=s.get("lighting") or {}, locked_fields=s.get("locked_fields") or [],
        )
        db.add(new_s)
        db.flush()
        scene_map[s.get("id", "")] = new_s

    prop_map: dict[str, Prop] = {}
    for index, p in enumerate(payload.get("props", []) or [], 1):
        new_p = Prop(project_id=proj.id, asset_code=f"PROP-{index:03d}", name=(p.get("name") or "未命名道具")[:80],
                     category=p.get("category") or "prop", description=p.get("description") or "",
                     design=p.get("design") or {}, locked_fields=p.get("locked_fields") or [])
        db.add(new_p)
        db.flush()
        prop_map[p.get("id", "")] = new_p

    from app.db.models import CompiledPrompt, ShotCharacter, ShotProp
    new_shots = 0
    shot_id_map: dict[str, str] = {}
    for i, s in enumerate(sorted(payload.get("shots", []), key=lambda x: x.get("order_index", 0))):
        dur = s.get("duration_ms", 5000)
        if not isinstance(dur, int) or dur <= 0:
            dur = 5000
        action = (s.get("action") or "（空镜头）").strip() or "（空镜头）"
        mapped_scene = scene_map.get(s.get("scene_id") or "")
        ns = Shot(
            name=str(s.get("name") or shot_name_from_action(action))[:80],
            project_id=proj.id, scene_id=mapped_scene.id if mapped_scene else None,
            order_index=i, start_ms=max(0, int(s.get("start_ms", 0))), duration_ms=min(dur, 600000),
            shot_size=s.get("shot_size", "medium"), camera_angle=s.get("camera_angle", "eye_level"),
            camera_motion=s.get("camera_motion", "static"), action=action,
            narrative_purpose=s.get("narrative_purpose", ""), director_notes=s.get("director_notes", ""),
        )
        db.add(ns)
        db.flush()
        new_shots += 1
        shot_id_map[s.get("id", "")] = ns.id
        for old_cid in s.get("character_ids", []) or []:
            if old_cid in char_map:
                db.add(ShotCharacter(shot_id=ns.id, character_id=char_map[old_cid].id))
        for old_pid in s.get("prop_ids", []) or []:
            if old_pid in prop_map:
                db.add(ShotProp(shot_id=ns.id, prop_id=prop_map[old_pid].id))

    prompts_restored = 0
    if include_prompts:
        model_id_map: dict[str, ModelVersion] = {}
        for m in payload.get("model_versions", []):
            existing = db.scalar(select(ModelVersion).where(
                ModelVersion.provider == m.get("provider", ""),
                ModelVersion.model_key == m.get("model_key", ""),
                ModelVersion.version_label == m.get("version_label", ""),
            ))
            if not existing:
                existing = ModelVersion(
                    provider=m.get("provider", "unknown")[:80], model_key=m.get("model_key", "unknown")[:80],
                    version_label=m.get("version_label", "imported")[:80], support_level=m.get("support_level", "prompt_export"),
                    verification_status=m.get("verification_status", "unverified"), capabilities=m.get("capabilities") or {},
                    constraints=m.get("constraints") or {}, documentation_url=m.get("documentation_url"),
                )
                db.add(existing)
                db.flush()
            model_id_map[m.get("id", "")] = existing

        for cp in payload.get("compiled_prompts", []):
            sid = shot_id_map.get(cp.get("shot_id", ""))
            mv = model_id_map.get(cp.get("model_version_id", ""))
            if sid and mv and cp.get("positive_prompt"):
                db.add(CompiledPrompt(
                    shot_id=sid, model_version_id=mv.id, template_version=cp.get("template_version", "v1")[:20],
                    shot_snapshot=cp.get("shot_snapshot") or {}, positive_prompt=cp["positive_prompt"],
                    negative_prompt=cp.get("negative_prompt"), required_assets=cp.get("required_assets") or [],
                    suggested_parameters=cp.get("suggested_parameters") or {}, warnings=cp.get("warnings") or [],
                ))
                prompts_restored += 1

    db.commit()
    db.refresh(proj)
    return proj, {"shots_created": new_shots, "characters_created": len(char_map), "scenes_created": len(scene_map), "compiled_prompts_created": prompts_restored}
