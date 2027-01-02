"""Local tela (sfumato-ai/tela) MiniMax-H3 integration API routes."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.db.base import get_db
from app.db.models import Shot, TelaJob
from app.services.tela import (
    cancel_job,
    default_output_dir,
    get_status,
    job_to_dict,
    logs_for_managed,
    pick_output_dir_dialog,
    preflight,
    refresh_job_status,
    start_background,
    stop_background,
    submit_job,
)
from app.services.tela_updates import check_tela_update, latest_tela_update_job, queue_tela_update, read_tela_update_job, run_tela_update

router = APIRouter(prefix="/api/v1")


class TelaServerStartBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tela_base_url: str | None = None
    extra_args: list[str] | None = None
    timeout_s: float | None = Field(default=None, gt=5, le=300)


class TelaServerStopBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tela_base_url: str | None = None
    pid: int | None = None


class TelaPreflightBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shot_id: str
    overrides: dict[str, Any] = Field(default_factory=dict)
    tela_base_url: str | None = None


class TelaSubmitBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shot_id: str
    overrides: dict[str, Any] = Field(default_factory=dict)
    confirm_local_gpu: bool = False
    tela_base_url: str | None = None
    output_dir: str | None = None


@router.get("/tela/status")
def tela_status(tela_base_url: str | None = Query(default=None)):
    return get_status(tela_base_url)


@router.get("/tela/update/check")
def tela_update_check():
    return check_tela_update()


class TelaUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: bool = False


@router.post("/tela/update", status_code=202)
def start_tela_update(payload: TelaUpdateRequest, background_tasks: BackgroundTasks):
    if not payload.confirm:
        raise ApiError(400, "CONFIRMATION_REQUIRED", "更新会下载并替换本机 tela 程序文件，请先确认")
    check = check_tela_update()
    if not check.get("check_ok"):
        raise ApiError(503, "TELA_UPDATE_CHECK_FAILED", check.get("error", "无法检查官方版本"))
    if not check.get("update_available"):
        raise ApiError(409, "TELA_ALREADY_LATEST", "当前 tela 已是最新版本")
    job = queue_tela_update()
    background_tasks.add_task(run_tela_update, job["id"])
    return {"job": job}


@router.get("/tela/update")
def latest_tela_update_status():
    return {"job": latest_tela_update_job()}


@router.get("/tela/update/{job_id}")
def tela_update_status(job_id: str):
    latest_tela_update_job()
    return {"job": read_tela_update_job(job_id)}


@router.post("/tela/server/start")
def tela_server_start(payload: TelaServerStartBody):
    """Start tela serve headless in the background (hidden window, --start-free lazy weights)."""
    return start_background(base_url=payload.tela_base_url, extra_args=payload.extra_args, timeout_s=payload.timeout_s)


@router.post("/tela/server/stop")
def tela_server_stop(payload: TelaServerStopBody):
    """Stop ONLY a tela serve process spawned by this CinePilot instance."""
    return stop_background(base_url=payload.tela_base_url, pid=payload.pid)


@router.get("/tela/server/logs")
def tela_server_logs(tela_base_url: str | None = Query(default=None)):
    return logs_for_managed(tela_base_url)


@router.post("/tela/preflight")
def tela_preflight(payload: TelaPreflightBody, db: Session = Depends(get_db)):
    """Check service/model/params/ref files before spending GPU time. Never submits."""
    s = db.get(Shot, payload.shot_id)
    if not s:
        raise ApiError(404, "SHOT_NOT_FOUND")
    return preflight(db, s, payload.overrides, base_url=payload.tela_base_url)


@router.post("/tela/jobs", status_code=201)
def create_tela_job(payload: TelaSubmitBody, db: Session = Depends(get_db)):
    """Explicit user-confirmed submission to local tela serve (auto-starts the service if enabled)."""
    if not payload.confirm_local_gpu:
        raise ApiError(400, "CONFIRMATION_REQUIRED", "提交到本地 tela 会占用本机 GPU 资源（约 2 分钟），请先确认后再提交")
    s = db.get(Shot, payload.shot_id)
    if not s:
        raise ApiError(404, "SHOT_NOT_FOUND")
    job = submit_job(db, s, payload.overrides, base_url=payload.tela_base_url, output_dir=payload.output_dir)
    return job_to_dict(job)


@router.get("/tela/output-dir")
def tela_output_dir():
    """Default folder for downloaded tela videos (placeholder shown when no custom path is chosen)."""
    return {"default_path": default_output_dir()}


@router.post("/tela/pick-output-dir")
def tela_pick_output_dir():
    """Open the native folder picker on this machine; returns the chosen path (empty when cancelled)."""
    return {"path": pick_output_dir_dialog()}


@router.get("/tela/jobs")
def list_tela_jobs(
    project_id: str | None = Query(default=None),
    shot_id: str | None = Query(default=None),
    tela_base_url: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    q = select(TelaJob).order_by(TelaJob.created_at.desc()).limit(100)
    if project_id:
        q = q.where(TelaJob.project_id == project_id)
    if shot_id:
        q = q.where(TelaJob.shot_id == shot_id)
    rows = db.scalars(q).all()
    out = []
    for r in rows:
        if r.status in ("queued", "running"):
            try:
                r = refresh_job_status(db, r, base_url=tela_base_url)
            except Exception:
                pass
        out.append(job_to_dict(r))
    return {"items": out}


@router.get("/tela/jobs/{job_id}")
def get_tela_job(job_id: str, tela_base_url: str | None = Query(default=None), db: Session = Depends(get_db)):
    j = db.get(TelaJob, job_id)
    if not j:
        raise ApiError(404, "NOT_FOUND", "tela 生成记录不存在")
    j = refresh_job_status(db, j, base_url=tela_base_url)
    return job_to_dict(j)


@router.post("/tela/jobs/{job_id}/cancel")
def cancel_tela_job(job_id: str, tela_base_url: str | None = Query(default=None), db: Session = Depends(get_db)):
    j = db.get(TelaJob, job_id)
    if not j:
        raise ApiError(404, "NOT_FOUND", "tela 生成记录不存在")
    return job_to_dict(cancel_job(db, j, base_url=tela_base_url))


@router.get("/tela/jobs/{job_id}/files/{filename}")
def serve_tela_result_file(job_id: str, filename: str, db: Session = Depends(get_db)):
    """Serve a downloaded result file by basename (guards against path traversal)."""
    safe = os.path.basename(filename)
    j = db.get(TelaJob, job_id)
    if not j:
        raise ApiError(404, "NOT_FOUND", "生成记录不存在")
    matches = [f for f in (j.result_files or []) if f.get("filename") == safe and f.get("local_path")]
    if not matches:
        raise ApiError(404, "NOT_FOUND", "结果文件不存在")
    p = Path(matches[0]["local_path"])
    if not p.is_file():
        raise ApiError(404, "NOT_FOUND", "本地结果文件已被移动或删除")
    return FileResponse(str(p), media_type=matches[0].get("media_type", "video/mp4"), filename=safe)
