"""MV assembly and local music-driven export routes."""
from __future__ import annotations

import os
import csv
import io
import json
import tempfile
import zipfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.db.base import get_db
from app.db.models import Project, Shot
from app.services.mv_render import build_mv_plan, get_mv_task, list_project_mv_tasks, list_shot_videos, shot_media_item, start_mv_render

router = APIRouter(prefix="/api/v1")


class MVRenderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    width: int = 1280
    height: int = 720
    burn_subtitles: bool = True
    use_score: bool = True
    timeline: list[dict] | None = None


@router.get("/projects/{project_id}/mv/plan")
def mv_plan(project_id: str, db: Session = Depends(get_db)):
    p = db.get(Project, project_id)
    if not p:
        raise ApiError(404, "PROJECT_NOT_FOUND")
    return build_mv_plan(db, project_id)


@router.get("/projects/{project_id}/mv/handoff")
def mv_handoff(project_id: str, timeline: str | None = Query(default=None), db: Session = Depends(get_db)):
    project = db.get(Project, project_id)
    if not project:
        raise ApiError(404, "PROJECT_NOT_FOUND")
    plan = build_mv_plan(db, project_id)
    if timeline:
        try:
            edits = json.loads(timeline)
            by_id = {it["shot_id"]: it for it in plan["items"]}
            ordered = []
            for edit in edits:
                item = by_id.get(edit.get("shot_id"))
                if item:
                    ordered.append((item, max(500, min(600000, int(edit.get("duration_ms", item["duration_ms"])))), max(0, int(edit.get("trim_start_ms", 0))), max(0, min(1500, int(edit.get("transition_ms", 350)))), edit.get("video_job_id"), edit.get("video_filename")))
            if ordered:
                plan["items"] = [x[0] for x in ordered]
                plan["edits"] = {x[0]["shot_id"]: {"duration_ms": x[1], "trim_start_ms": x[2], "transition_ms": x[3], "video_job_id": x[4], "video_filename": x[5]} for x in ordered}
        except (ValueError, TypeError, AttributeError):
            raise ApiError(422, "INVALID_TIMELINE", "剪辑时间线参数无效")
    buffer = tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024, mode="w+b")
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        manifest = {"project": {"id": project.id, "name": project.name, "aspect_ratio": project.aspect_ratio}, "shots": []}
        edl = io.StringIO()
        writer = csv.writer(edl)
        writer.writerow(["edit", "shot_id", "source_file", "source_in_ms", "timeline_start_ms", "duration_ms", "transition_ms", "caption"])
        cursor = 0
        subtitles = []
        for i, item in enumerate(plan["items"], 1):
            edit = (plan.get("edits") or {}).get(item["shot_id"], {})
            if edit.get("video_job_id"):
                selected = next((v for v in item.get("video_versions", []) if v.get("job_id") == edit["video_job_id"] and (not edit.get("video_filename") or v.get("filename") == edit["video_filename"])), None)
                item = {**item, "video": selected or item.get("video")}
            video = item.get("video")
            source_name = ""
            if video and Path(video["path"]).is_file():
                source_name = f"media/S{i:03d}_{Path(video['filename']).name}"
                archive.write(video["path"], source_name)
            dur = int(edit.get("duration_ms", item["duration_ms"]))
            manifest["shots"].append({"index": i, "shot_id": item["shot_id"], "caption": item["caption"], "duration_ms": dur, "media": source_name, "media_status": "ready" if source_name else "missing", "video_job_id": video.get("job_id") if video else None, "video_source": video.get("source") if video else None, "video_filename": video.get("filename") if video else None})
            writer.writerow([i, item["shot_id"], source_name, edit.get("trim_start_ms", 0), cursor, dur, edit.get("transition_ms", 350), item["caption"]])
            if item["caption"]:
                subtitles.append(f"{len(subtitles)+1}\n{_handoff_srt(cursor)} --> {_handoff_srt(cursor + dur)}\n{item['caption'].replace(chr(10), ' ')}\n")
            cursor += dur
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        archive.writestr("timeline.edl.csv", edl.getvalue())
        archive.writestr("subtitles.srt", "\n".join(subtitles))
        archive.writestr("README.txt", "CinePilot 本地剪辑交接包\nmedia/ 为按分镜编号整理的源片段；timeline.edl.csv 提供顺序与时长；subtitles.srt 为字幕草稿。可导入常见剪辑软件后继续精剪。\n")
    buffer.seek(0)
    def chunks():
        try:
            while chunk := buffer.read(1024 * 1024):
                yield chunk
        finally:
            buffer.close()
    return StreamingResponse(chunks(), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="CinePilot-{project_id[:8]}-handoff.zip"'})


def _handoff_srt(ms: int) -> str:
    h, rem = divmod(max(0, ms), 3600000)
    m, rem = divmod(rem, 60000)
    s, milli = divmod(rem, 1000)
    return f"{h:02}:{m:02}:{s:02},{milli:03}"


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
        burn_subtitles=payload.burn_subtitles, use_score=payload.use_score, timeline=payload.timeline,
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


class VideoSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["tela", "comfyui"]
    job_id: str
    filename: str


@router.put("/shots/{shot_id}/video-selection")
def select_shot_video(shot_id: str, payload: VideoSelection, db: Session = Depends(get_db)):
    shot = db.get(Shot, shot_id)
    if not shot:
        raise ApiError(404, "SHOT_NOT_FOUND")
    if not any(v["source"] == payload.source and v["job_id"] == payload.job_id and v["filename"] == payload.filename
               for v in list_shot_videos(db, shot_id)):
        raise ApiError(404, "VIDEO_NOT_FOUND", "该视频不属于此镜头或本地文件已不存在")
    shot.selected_video_source = payload.source
    shot.selected_video_job_id = payload.job_id
    shot.selected_video_filename = payload.filename
    db.commit()
    return shot_media_item(db, shot)


@router.delete("/shots/{shot_id}/video-selection")
def reset_shot_video_selection(shot_id: str, db: Session = Depends(get_db)):
    shot = db.get(Shot, shot_id)
    if not shot:
        raise ApiError(404, "SHOT_NOT_FOUND")
    shot.selected_video_source = None
    shot.selected_video_job_id = None
    shot.selected_video_filename = None
    db.commit()
    return shot_media_item(db, shot)


@router.get("/shots/{shot_id}/compiled-prompt")
def shot_compiled_prompt(shot_id: str, engine: str = "tela", template: bool = True,
                         template_id: str | None = None, has_input_image: bool = False,
                         generation_mode: str = "auto", db: Session = Depends(get_db)):
    """Return backend-compiled prompt for a shot (English visual + character/scene English traits). No GPU calls."""
    from app.db.models import Shot
    shot = db.get(Shot, shot_id)
    if not shot:
        raise ApiError(404, "SHOT_NOT_FOUND")
    from app.services.model_registry import english_default_prompt, english_visual_of
    if not english_visual_of(shot):
        return {"prompt": "", "plain_english": "", "cn": (shot.action or "").strip(), "has_visual_en": False}
    # Reading a prompt uses cached image descriptions only. Image analysis is
    # performed by the explicit analysis / visual-prompt generation actions.
    conditioned = None
    if engine == "tela" and generation_mode in ("t2va", "fl2va", "ref2va"):
        conditioned = generation_mode != "t2va"
    if engine == "comfy" and template_id:
        from app.db.models import ComfyWorkflowTemplate
        from app.services.comfyui import pick_auto_input_image
        workflow = db.get(ComfyWorkflowTemplate, template_id)
        if workflow:
            conditioned = has_input_image or bool(pick_auto_input_image(db, workflow, shot, {}))
    plain_en = english_default_prompt(db, shot, image_conditioned=conditioned)
    cn = (shot.action or "").strip()
    if engine == "tela":
        from app.services.tela import compile_h3_prompt
        overrides = {"use_h3_template": template}
        if generation_mode in ("t2va", "fl2va", "ref2va"):
            overrides["_mode"] = generation_mode
        text = compile_h3_prompt(shot, shot.project, list(shot.characters or []), shot.scene, overrides, db=db)
    else:
        text = plain_en
    return {"prompt": text, "plain_english": plain_en, "cn": cn, "has_visual_en": bool(english_visual_of(shot))}
