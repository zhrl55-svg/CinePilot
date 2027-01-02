"""Local ComfyUI integration API routes (F012)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.db.base import get_db
from app.db.models import ComfyJob, ComfyWorkflowTemplate, Shot
from app.image_limits import MAX_IMAGE_BYTES
from app.services.comfyui import (
    STARTER_API_TEMPLATES,
    cancel_job,
    compute_frames_for_model,
    fetch_object_info_safe,
    get_status,
    install_preset_template,
    job_to_dict,
    pick_auto_input_image,
    preflight_workflow,
    prepare_submission,
    refresh_job_status,
    save_template_from_json,
    submit_job,
    template_to_dict,
    template_identity,
    unique_template_groups,
    update_template_mapping,
    upload_image_to_comfy,
)
from app.services.comfyui_process import (
    build_launch_plan,
    detect_installations,
    logs_for_managed,
    managed_status,
    start_background,
    stop_background,
)

router = APIRouter(prefix="/api/v1")




class TemplateImportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    model_family: str = Field(default="custom", max_length=60)
    workflow: dict[str, Any]
    slot_mapping: dict[str, Any] | None = None
    comfyui_base_url: str | None = None


class LocalFileImportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_path: str = Field(min_length=1, max_length=600)
    name: str | None = Field(default=None, max_length=120)
    model_family: str = Field(default="auto", max_length=60)
    comfyui_base_url: str | None = None


class TemplateMappingUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slot_mapping: dict[str, Any]
    name: str | None = Field(default=None, max_length=120)


class ComfySubmitBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template_id: str
    shot_id: str
    overrides: dict[str, Any] = Field(default_factory=dict)
    confirm_cloud_risk: bool = False
    confirm_local_gpu: bool = False
    comfyui_base_url: str | None = None


@router.get("/comfyui/status")
def comfyui_status(comfyui_base_url: str | None = Query(default=None)):
    st = get_status(comfyui_base_url)
    obj_keys_count = 0
    if st["online"]:
        info = fetch_object_info_safe(st["base_url"])
        obj_keys_count = len(info)
    st["registered_node_types"] = obj_keys_count
    return st


class ServerStartBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    comfyui_base_url: str | None = None
    install_dir: str | None = None
    extra_args: list[str] | None = None
    timeout_s: float | None = Field(default=None, gt=5, le=600)


class ServerStopBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    comfyui_base_url: str | None = None
    pid: int | None = None


@router.get("/comfyui/server/installations")
def comfyui_server_installations(comfyui_base_url: str | None = Query(default=None)):
    installs = detect_installations()
    plan_preview = None
    plan_error = None
    try:
        plan_preview = build_launch_plan(install_dir=None, base_url=comfyui_base_url)
    except ApiError as exc:
        plan_error = exc.message
    return {
        "installations": installs,
        "default_plan": plan_preview,
        "default_plan_error": plan_error,
        "managed": managed_status(comfyui_base_url),
    }


@router.post("/comfyui/server/start")
def comfyui_server_start(payload: ServerStartBody):
    """Start a headless ComfyUI process in the background (never opens GUI or browser)."""
    return start_background(
        base_url=payload.comfyui_base_url, install_dir=payload.install_dir,
        extra_args=payload.extra_args, timeout_s=payload.timeout_s,
    )


@router.post("/comfyui/server/stop")
def comfyui_server_stop(payload: ServerStopBody):
    """Stop ONLY a ComfyUI process that CinePilot itself launched."""
    return stop_background(base_url=payload.comfyui_base_url, pid=payload.pid)


@router.get("/comfyui/server/logs")
def comfyui_server_logs(comfyui_base_url: str | None = Query(default=None)):
    return logs_for_managed(comfyui_base_url)


class PreflightBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template_id: str
    shot_id: str | None = None
    overrides: dict[str, Any] = Field(default_factory=dict)
    comfyui_base_url: str | None = None


@router.post("/comfyui/preflight")
def comfyui_preflight(payload: PreflightBody, db: Session = Depends(get_db)):
    """Offline-by-ComfyUI check: verifies nodes & model files exist in live /object_info. Never submits a job."""
    t = db.get(ComfyWorkflowTemplate, payload.template_id)
    if not t:
        raise ApiError(404, "NOT_FOUND", "工作流模板不存在")
    info = fetch_object_info_safe(payload.comfyui_base_url)
    if not info:
        raise ApiError(503, "COMFYUI_OFFLINE", f"无法从 {payload.comfyui_base_url or '默认 ComfyUI 地址'} 获取 /object_info，请先启动 ComfyUI。")
    overrides = dict(payload.overrides or {})
    overrides["confirm_cloud_risk"] = True  # let preflight collect cloud_risk_nodes for reporting instead of raising
    if payload.shot_id:
        s = db.get(Shot, payload.shot_id)
        if not s:
            raise ApiError(404, "SHOT_NOT_FOUND")
        wf, _ = prepare_submission(db, t, s, overrides)
    else:
        from app.adapters.comfyui import apply_slot_values
        wf = apply_slot_values(t.workflow_json or {}, t.slot_mapping or {}, {}, override_links=True)
    return preflight_workflow(wf, info)


class UploadImageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_path: str = Field(min_length=1, max_length=800)
    comfyui_base_url: str | None = None


@router.post("/comfyui/upload-image")
def comfyui_upload_image(payload: UploadImageBody):
    """Upload a local first-frame image (given by path) to ComfyUI /upload/image."""
    p = Path(payload.file_path).expanduser().resolve()
    if not p.is_file():
        raise ApiError(422, "VALIDATION_ERROR", f"图片文件不存在：{p}")
    ext = p.suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        raise ApiError(422, "VALIDATION_ERROR", "仅支持 png / jpg / jpeg / webp 图片文件")
    size = p.stat().st_size
    if not size or size > MAX_IMAGE_BYTES:
        raise ApiError(413, "PAYLOAD_TOO_LARGE", "图片为空或超过 25MB 上限")
    try:
        res = upload_image_to_comfy(p.read_bytes(), p.name, base_url=payload.comfyui_base_url)
    except Exception as exc:
        raise ApiError(503, "COMFYUI_UPLOAD_FAILED", f"上传图片到 ComfyUI 失败：{str(exc)[:300]}") from exc
    return {"image_ref": res["image_ref"], "filename": p.name}


@router.get("/comfyui/local-workflows")
def list_local_workflows(directory: str | None = Query(default=None, max_length=400)):
    """Optional convenience: list .json workflow files inside a user-specified local directory (read-only)."""
    dirs_to_try = []
    if directory:
        dirs_to_try.append(Path(directory))
    dirs_to_try.append(Path("workflows"))
    out = []
    for d in dirs_to_try:
        if d.is_dir():
            for f in sorted(d.glob("*.json"))[:200]:
                out.append({"file_name": f.name, "full_path": str(f.resolve()), "size_kb": round(f.stat().st_size / 1024, 1)})
            return {"directory": str(d.resolve()), "files": out}
    return {"directory": str(dirs_to_try[0].resolve()), "files": [], "hint": "传入 ?directory= 指定你本地 ComfyUI 工作流文件夹路径（例如 D:/Comfy-Desktop/工作流）即可列出文件"}


@router.post("/comfyui/workflows/import-local-file", status_code=201)
def import_local_workflow_file(payload: LocalFileImportBody, db: Session = Depends(get_db)):
    import json
    p = Path(payload.file_path).expanduser().resolve()
    if not p.is_file() or p.suffix.lower() != ".json":
        raise ApiError(422, "VALIDATION_ERROR", f"文件不存在或不是 .json 文件：{p}")
    if p.stat().st_size > 5 * 1024 * 1024:
        raise ApiError(413, "PAYLOAD_TOO_LARGE", "工作流 JSON 文件超过 5MB 上限")
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ApiError(422, "VALIDATION_ERROR", f"JSON 解析失败：{exc}") from exc

    family = payload.model_family
    if family == "auto":
        fn = p.name.lower()
        content_types = " ".join(str(n.get("type", n.get("class_type", ""))) for n in (raw.get("nodes") or raw.values()) if isinstance(n, dict)).lower()
        if "ltx2.5" in fn or "ltx-2.5" in fn or "ltx25" in fn:
            family = "ltx25"
        elif "ltx" in fn or "ltx" in content_types:
            family = "ltx23"
        elif "h3" in fn or "minimax" in fn or "minimax" in content_types:
            family = "minimax_h3"
        else:
            family = "custom"
    t, meta = save_template_from_json(db, payload.name or p.stem, raw, family, base_url=payload.comfyui_base_url)
    return {"template": template_to_dict(t), **meta, "imported_from": str(p)}


@router.get("/comfyui/presets")
def list_comfy_presets():
    return {"items": [{"preset_key": k, "name": v["name"], "model_family": v["model_family"], "note": v["note"]} for k, v in STARTER_API_TEMPLATES.items()]}


@router.post("/comfyui/presets/{preset_key}/install", status_code=201)
def install_comfy_preset(preset_key: str, comfyui_base_url: str | None = Query(default=None), db: Session = Depends(get_db)):
    t = install_preset_template(db, preset_key, base_url=comfyui_base_url)
    return {"template": template_to_dict(t)}


@router.get("/comfyui/templates")
def list_comfy_templates(model_family: str | None = Query(default=None), db: Session = Depends(get_db)):
    q = select(ComfyWorkflowTemplate).order_by(ComfyWorkflowTemplate.created_at.desc())
    if model_family:
        q = q.where(ComfyWorkflowTemplate.model_family == model_family)
    rows = db.scalars(q).all()
    groups = unique_template_groups(list(rows))
    groups.sort(key=lambda group: group[0].created_at.timestamp(), reverse=True)
    return {"items": [{**template_to_dict(row), "duplicate_ids": duplicates} for row, duplicates in groups]}


@router.get("/comfyui/templates/{template_id}")
def get_comfy_template(template_id: str, db: Session = Depends(get_db)):
    t = db.get(ComfyWorkflowTemplate, template_id)
    if not t:
        raise ApiError(404, "NOT_FOUND", "工作流模板不存在")
    return template_to_dict(t)


@router.post("/comfyui/templates/import", status_code=201)
def import_comfy_template(payload: TemplateImportBody, db: Session = Depends(get_db)):
    try:
        t, meta = save_template_from_json(db, payload.name, payload.workflow, payload.model_family, payload.slot_mapping, base_url=payload.comfyui_base_url)
    except ValueError as exc:
        raise ApiError(422, "VALIDATION_ERROR", str(exc)) from exc
    return {"template": template_to_dict(t), **meta}


@router.patch("/comfyui/templates/{template_id}")
def patch_comfy_template(template_id: str, payload: TemplateMappingUpdate, db: Session = Depends(get_db)):
    t = db.get(ComfyWorkflowTemplate, template_id)
    if not t:
        raise ApiError(404, "NOT_FOUND", "工作流模板不存在")
    t = update_template_mapping(db, t, payload.slot_mapping, payload.name)
    return template_to_dict(t)


@router.post("/comfyui/templates/{template_id}/repair-outputs")
def repair_template_outputs(template_id: str, db: Session = Depends(get_db)):
    """Persistently add missing latent-decode + SaveVideo output stage to a skeleton template."""
    from app.services.comfyui import auto_mapping, detect_cloud_risk, detect_slots, ensure_output_stage, has_output_node
    t = db.get(ComfyWorkflowTemplate, template_id)
    if not t:
        raise ApiError(404, "NOT_FOUND", "工作流模板不存在")
    if has_output_node(t.workflow_json or {}):
        return {"template": template_to_dict(t), "repaired": False, "message": "该模板已包含输出节点，无需补全"}
    wf = ensure_output_stage(t.workflow_json or {}, t.model_family)
    t.workflow_json = wf
    sm = dict(t.slot_mapping or {})
    for k, v in auto_mapping(detect_slots(wf)).items():
        if not sm.get(k):
            sm[k] = v
    # Ensure fps mapped to CreateVideo if present
    for nid, n in wf.items():
        if n.get("class_type") == "CreateVideo" and "fps" in (n.get("inputs") or {}):
            sm["fps"] = {"node_id": nid, "field": "fps"}
            break
    t.slot_mapping = sm
    t.cloud_risk_nodes = detect_cloud_risk(wf)
    db.commit()
    db.refresh(t)
    return {"template": template_to_dict(t), "repaired": True, "message": "已自动补齐潜空间解码与 SaveVideo 输出节点，现在可直接提交"}


@router.delete("/comfyui/templates/{template_id}", status_code=204)
def delete_comfy_template(template_id: str, include_duplicates: bool = False, db: Session = Depends(get_db)):
    t = db.get(ComfyWorkflowTemplate, template_id)
    if not t:
        raise ApiError(404, "NOT_FOUND", "工作流模板不存在")
    if include_duplicates:
        candidates = db.scalars(select(ComfyWorkflowTemplate).where(
            ComfyWorkflowTemplate.model_family == t.model_family,
        )).all()
        identity = template_identity(t.workflow_json, t.slot_mapping, t.model_family)
        for candidate in candidates:
            if template_identity(candidate.workflow_json, candidate.slot_mapping, candidate.model_family) == identity:
                db.delete(candidate)
    else:
        db.delete(t)
    db.commit()
    return None


class ComfyPreviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template_id: str
    shot_id: str
    overrides: dict[str, Any] = Field(default_factory=dict)


@router.post("/comfyui/preview")
def preview_comfy_workflow(payload: ComfyPreviewBody, db: Session = Depends(get_db)):
    """Dry preview of what would be sent to ComfyUI (never submits)."""
    t = db.get(ComfyWorkflowTemplate, payload.template_id)
    if not t:
        raise ApiError(404, "NOT_FOUND", "工作流模板不存在")
    s = db.get(Shot, payload.shot_id)
    if not s:
        raise ApiError(404, "SHOT_NOT_FOUND")
    wf, pos = prepare_submission(db, t, s, payload.overrides)
    return {
        "would_send_node_count": len(wf), "compiled_prompt_text": pos,
        "preview_prompt_keys": sorted(wf.keys())[:10],
        "injected_slots": t.slot_mapping,
        "computed_length_frames_hint": compute_frames_for_model(s.duration_ms, t.model_family),
        "auto_input_image": (lambda r: {"id": r.id, "name": r.original_name, "role": r.role} if r else None)(pick_auto_input_image(db, t, s, payload.overrides or {})),
    }


@router.post("/comfyui/jobs", status_code=201)
def create_comfy_job(payload: ComfySubmitBody, db: Session = Depends(get_db)):
    """Explicit user-confirmed submission to local ComfyUI."""
    if not payload.confirm_local_gpu:
        raise ApiError(400, "CONFIRMATION_REQUIRED", "提交到本地 ComfyUI 会占用本机 GPU 资源，请在前端勾选确认后再提交")
    t = db.get(ComfyWorkflowTemplate, payload.template_id)
    if not t:
        raise ApiError(404, "NOT_FOUND", "工作流模板不存在")
    s = db.get(Shot, payload.shot_id)
    if not s:
        raise ApiError(404, "SHOT_NOT_FOUND")
    overrides = dict(payload.overrides or {})
    overrides["confirm_cloud_risk"] = payload.confirm_cloud_risk
    job = submit_job(db, t, s, overrides, base_url=payload.comfyui_base_url)
    return job_to_dict(job)


@router.get("/comfyui/jobs")
def list_comfy_jobs(project_id: str | None = Query(default=None), shot_id: str | None = Query(default=None), comfyui_base_url: str | None = Query(default=None), db: Session = Depends(get_db)):
    q = select(ComfyJob).order_by(ComfyJob.created_at.desc()).limit(100)
    if project_id:
        q = q.where(ComfyJob.project_id == project_id)
    if shot_id:
        q = q.where(ComfyJob.shot_id == shot_id)
    rows = db.scalars(q).all()
    # Refresh active ones best-effort (only if online; catch quickly)
    out = []
    for r in rows:
        if r.status in ("queued", "running"):
            try:
                r = refresh_job_status(db, r, base_url=comfyui_base_url)
            except Exception:
                pass
        out.append(job_to_dict(r))
    return {"items": out}


@router.get("/comfyui/jobs/{job_id}")
def get_comfy_job(job_id: str, comfyui_base_url: str | None = Query(default=None), db: Session = Depends(get_db)):
    j = db.get(ComfyJob, job_id)
    if not j:
        raise ApiError(404, "NOT_FOUND", "ComfyUI 生成记录不存在")
    j = refresh_job_status(db, j, base_url=comfyui_base_url)
    return job_to_dict(j)


@router.post("/comfyui/jobs/{job_id}/cancel")
def cancel_comfy_job(job_id: str, comfyui_base_url: str | None = Query(default=None), db: Session = Depends(get_db)):
    j = db.get(ComfyJob, job_id)
    if not j:
        raise ApiError(404, "NOT_FOUND", "ComfyUI 生成记录不存在")
    return job_to_dict(cancel_job(db, j, base_url=comfyui_base_url))


@router.get("/comfyui/jobs/{job_id}/files/{filename}")
def serve_comfy_result_file(job_id: str, filename: str, db: Session = Depends(get_db)):
    """Serve a downloaded result file by basename (guards against path traversal)."""
    import os
    safe = os.path.basename(filename)
    j = db.get(ComfyJob, job_id)
    if not j:
        raise ApiError(404, "NOT_FOUND", "生成记录不存在")
    matches = [f for f in (j.result_files or []) if f.get("filename") == safe and f.get("local_path")]
    if not matches:
        raise ApiError(404, "NOT_FOUND", "结果文件不存在")
    p = Path(matches[0]["local_path"])
    if not p.is_file():
        raise ApiError(404, "NOT_FOUND", "本地结果文件已被移动或删除")
    return FileResponse(str(p), media_type=matches[0].get("media_type", "application/octet-stream"), filename=safe)
