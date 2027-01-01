"""MV assembly and local music-driven export routes."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.db.base import get_db
from app.db.models import Project
from app.services.mv_render import build_mv_plan, get_mv_task, list_project_mv_tasks, start_mv_render

router = APIRouter(prefix="/api/v1")


class MVRenderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    width: int = 1280
    height: int = 720
    burn_subtitles: bool = True
    use_score: bool = True


@router.get("/projects/{project_id}/mv/plan")
def mv_plan(project_id: str, db: Session = Depends(get_db)):
    p = db.get(Project, project_id)
    if not p:
        raise ApiError(404, "PROJECT_NOT_FOUND")
    return build_mv_plan(db, project_id)


@router.post("/projects/{project_id}/mv/render", status_code=202)
def mv_render(project_id: str, payload: MVRenderBody, db: Session = Depends(get_db)):
    p = db.get(Project, project_id)
    if not p:
        raise ApiError(404, "PROJECT_NOT_FOUND")
    w = max(160, min(1920, int(payload.width) // 2 * 2))
    h = max(120, min(1920, int(payload.height) // 2 * 2))
    import app.main as main_mod
    return start_mv_render(
        db, project_id, main_mod.SessionLocal, width=w, height=h,
        burn_subtitles=payload.burn_subtitles, use_score=payload.use_score,
    )


@router.get("/projects/{project_id}/mv/renders")
def list_mv_renders(project_id: str):
    return {"items": sorted(list_project_mv_tasks(project_id), key=lambda x: x["task_id"], reverse=True)}


@router.get("/mv/renders/{task_id}")
def get_mv_render(task_id: str):
    t = get_mv_task(task_id)
    if not t:
        raise ApiError(404, "NOT_FOUND", "MV 合成任务不存在（重启后端后内存任务记录清空，已生成的 MP4 文件仍保留在 data/mv_renders 目录中）")
    return t


@router.get("/mv/renders/{task_id}/files/{filename}")
def serve_mv_file(task_id: str, filename: str):
    t = get_mv_task(task_id)
    if not t or t.get("status") != "succeeded" or not t.get("output_path"):
        raise ApiError(404, "NOT_FOUND", "MV 视频尚未生成完成")
    safe = os.path.basename(filename)
    p = Path(t["output_path"])
    if p.name != safe or not p.is_file():
        raise ApiError(404, "NOT_FOUND", "MV 文件不存在")
    return FileResponse(str(p), media_type="video/mp4", filename=safe)


@router.get("/gpu/status")
def gpu_status_route():
    from app.services.gpu_coordinator import gpu_status
    return gpu_status()


class GpuFreeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    engine: str = "all"  # tela | comfyui | all


@router.post("/gpu/free")
def gpu_free_route(payload: GpuFreeBody, db: Session = Depends(get_db)):
    from app.api.errors import ApiError as _ApiError
    if payload.engine not in ("tela", "comfyui", "all"):
        raise _ApiError(422, "VALIDATION_ERROR", "engine 只能是 tela / comfyui / all")
    from app.services.gpu_coordinator import free_gpu
    return free_gpu(db, payload.engine)


@router.get("/projects/{project_id}/shot-media")
def shot_media_route(project_id: str, db: Session = Depends(get_db)):
    from app.services.mv_render import shot_media_summary
    p = db.get(Project, project_id)
    if not p:
        raise ApiError(404, "PROJECT_NOT_FOUND")
    return shot_media_summary(db, project_id)


@router.get("/shots/{shot_id}/compiled-prompt")
def shot_compiled_prompt(shot_id: str, engine: str = "tela", template: bool = True, db: Session = Depends(get_db)):
    """Return backend-compiled prompt for a shot (English visual + character/scene English traits). No GPU calls."""
    from app.db.models import Shot
    shot = db.get(Shot, shot_id)
    if not shot:
        raise ApiError(404, "SHOT_NOT_FOUND")
    # Analyze reference / keyframe images lacking a vision caption (cached per file; no-op when no vision LLM configured)
    try:
        from app.services.image_vision import ensure_refs_described
        ensure_refs_described(db, shot, limit=5)
    except Exception:
        pass
    from app.services.model_registry import english_default_prompt, english_visual_of
    plain_en = english_default_prompt(db, shot)
    cn = (shot.action or "").strip()
    if engine == "tela":
        from app.services.tela import compile_h3_prompt
        text = compile_h3_prompt(shot, shot.project, list(shot.characters or []), shot.scene, {"use_h3_template": template}, db=db)
    else:
        text = plain_en
    return {"prompt": text, "plain_english": plain_en, "cn": cn, "has_visual_en": bool(english_visual_of(shot))}
