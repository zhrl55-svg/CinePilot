"""Character and scene concept image import and storyboard injection."""
from __future__ import annotations

import json
import random
import uuid
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.comfyui import apply_slot_values, auto_mapping, detect_cloud_risk, detect_slots, normalize_workflow
from app.api.errors import ApiError
from app.db.base import get_db
from app.db.models import AssetImage, AssetImageGenerationJob, Character, Prop, Scene, Shot, ShotCharacter, ShotProp
from app.services.comfyui import friendly_comfy_error, get_client, has_output_node
from app.services.asset_image_injection import inject_image_into_shot
from app.services.shot_refs import MAX_REF_BYTES, sniff_image_mime
from app.settings import settings

router = APIRouter(prefix="/api/v1")
ASSET_IMAGE_ROOT = Path(__file__).resolve().parents[2] / "data" / "asset_images"
Z_IMAGE_FILES = {
    "UNETLoader": ("unet_name", "z_image_turbo_int8_convrot.safetensors"),
    "CLIPLoader": ("clip_name", "qwen_3_4b_fp8_mixed.safetensors"),
    "VAELoader": ("vae_name", "ae.safetensors"),
}


def _z_image_workflow(prompt: str, width: int, height: int, seed: int) -> dict:
    # Native ComfyUI API graph matching the official Z-Image-Turbo INT8 template.
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": Z_IMAGE_FILES["UNETLoader"][1], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": Z_IMAGE_FILES["CLIPLoader"][1], "type": "lumina2", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": Z_IMAGE_FILES["VAELoader"][1]}},
        "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3.0}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
        "6": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["5", 0]}},
        "7": {"class_type": "EmptySD3LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "8": {"class_type": "KSampler", "inputs": {"model": ["4", 0], "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0], "seed": seed, "steps": 8, "cfg": 1.0, "sampler_name": "res_multistep", "scheduler": "simple", "denoise": 1.0}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": "cinepilot/assets"}},
    }


def _image_workflow(prompt: str, width: int, height: int, seed: int, object_info: dict) -> dict:
    """Build a local API graph from the user's selected ComfyUI workflow."""
    if not settings.comfyui_image_workflow_path.strip():
        return _z_image_workflow(prompt, width, height, seed)
    path = Path(settings.comfyui_image_workflow_path).expanduser()
    if not path.is_file() or path.stat().st_size > 5 * 1024 * 1024:
        raise ApiError(400, "IMAGE_WORKFLOW_INVALID", "已选生图工作流不存在或大于 5 MB，请在本地引擎设置中重新选择")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        workflow, _ = normalize_workflow(raw, object_info)
    except Exception as exc:
        raise ApiError(422, "IMAGE_WORKFLOW_INVALID", f"无法读取所选工作流：{str(exc)[:200]}") from exc
    if detect_cloud_risk(workflow):
        raise ApiError(422, "IMAGE_WORKFLOW_NOT_LOCAL", "角色/场景自动生图只允许本地工作流，请移除云端节点后重新扫描")
    if not has_output_node(workflow, object_info):
        raise ApiError(422, "IMAGE_WORKFLOW_NO_OUTPUT", "所选工作流没有可识别的图片输出节点")
    slots = detect_slots(workflow)
    mapping = auto_mapping(slots)
    if not mapping.get("prompt"):
        raise ApiError(422, "IMAGE_WORKFLOW_NO_PROMPT", "没有识别到正向提示词输入；请在 ComfyUI 中保存为 API 工作流后重新选择")
    try:
        return apply_slot_values(workflow, mapping, {"prompt": prompt, "width": width, "height": height, "seed": seed}, override_links=True)
    except (KeyError, TypeError, ValueError) as exc:
        raise ApiError(422, "IMAGE_WORKFLOW_INVALID", f"无法填入提示词或尺寸：{str(exc)[:200]}") from exc


def _job_dict(job: AssetImageGenerationJob, image: AssetImage | None = None) -> dict:
    return {
        "id": job.id, "project_id": job.project_id, "asset_type": job.asset_type, "asset_id": job.asset_id,
        "status": job.status, "error_message": job.error_message, "result_image": _image_dict(image, "comfyui") if image else None,
        "width": job.width, "height": job.height, "seed": job.seed,
    }


def _refresh_generation_job(db: Session, job: AssetImageGenerationJob, client) -> AssetImageGenerationJob:
    if job.status not in ("queued", "running") or not job.prompt_id:
        return job
    try:
        history = client.history(job.prompt_id)
    except Exception as exc:
        job.error_message = f"读取本地 ComfyUI 任务失败：{str(exc)[:240]}"
        db.commit()
        return job
    entry = history.get(job.prompt_id)
    if not entry:
        return job
    status = entry.get("status") or {}
    if status.get("status_str") == "error":
        job.status = "failed"
        job.error_message = friendly_comfy_error(str(status.get("messages") or "ComfyUI 执行失败"))
        job.finished_at = datetime.now(UTC)
        db.commit()
        return job
    if not status.get("completed") and status.get("status_str") != "success":
        return job

    output_images = [img for out in (entry.get("outputs") or {}).values() if isinstance(out, dict) for img in (out.get("images") or []) if isinstance(img, dict) and img.get("filename")]
    if not output_images:
        job.status = "failed"
        job.error_message = "ComfyUI 任务完成，但没有返回图片输出。"
        job.finished_at = datetime.now(UTC)
        db.commit()
        return job
    result = output_images[0]
    try:
        content = client.download_view(result["filename"], result.get("subfolder", ""), result.get("type", "output"))
    except Exception as exc:
        job.status = "failed"
        job.error_message = f"下载 ComfyUI 生成图片失败：{str(exc)[:240]}"
        job.finished_at = datetime.now(UTC)
        db.commit()
        return job
    mime = sniff_image_mime(content)
    if not mime:
        job.status = "failed"
        job.error_message = "ComfyUI 输出不是支持的 PNG/JPG/WEBP 图片。"
        job.finished_at = datetime.now(UTC)
        db.commit()
        return job

    extension = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}[mime]
    folder = ASSET_IMAGE_ROOT / job.project_id / job.asset_id
    folder.mkdir(parents=True, exist_ok=True)
    image_id = str(uuid.uuid4())
    path = folder / f"{image_id}{extension}"
    path.write_bytes(content)
    image = AssetImage(
        id=image_id, project_id=job.project_id, asset_type=job.asset_type, asset_id=job.asset_id,
        original_name=f"Z-Image-Turbo-{job.seed}{extension}", stored_path=str(path.resolve()), mime_type=mime,
        size_bytes=len(content), prompt=job.prompt,
    )
    db.add(image)
    db.flush()
    job.result_image_id = image.id
    job.status = "succeeded"
    job.finished_at = datetime.now(UTC)
    db.commit()
    return job


def _asset_or_404(db: Session, asset_type: str, asset_id: str):
    model = {"character": Character, "scene": Scene, "prop": Prop}.get(asset_type)
    if model is None:
        raise ApiError(404, "ASSET_NOT_FOUND")
    asset = db.get(model, asset_id)
    if not asset:
        raise ApiError(404, "ASSET_NOT_FOUND", "角色或场景不存在")
    return asset


def _image_dict(item: AssetImage, source: str = "local") -> dict:
    return {
        "id": item.id, "project_id": item.project_id, "asset_type": item.asset_type,
        "asset_id": item.asset_id, "original_name": item.original_name, "mime_type": item.mime_type,
        "size_bytes": item.size_bytes, "prompt": item.prompt, "is_confirmed": bool(item.is_confirmed), "source": source,
        "file_url": f"/api/v1/asset-images/{item.id}/file", "created_at": item.created_at.isoformat() if item.created_at else None,
    }


@router.get("/assets/{asset_type}/{asset_id}/images")
def list_asset_images(asset_type: str, asset_id: str, db: Session = Depends(get_db)):
    if asset_type not in ("character", "scene", "prop"):
        raise ApiError(404, "ASSET_NOT_FOUND")
    asset = _asset_or_404(db, asset_type, asset_id)
    rows = db.scalars(select(AssetImage).where(
        AssetImage.project_id == asset.project_id, AssetImage.asset_type == asset_type, AssetImage.asset_id == asset_id,
    ).order_by(AssetImage.created_at.desc())).all()
    generated_ids = set(db.scalars(select(AssetImageGenerationJob.result_image_id).where(
        AssetImageGenerationJob.result_image_id.in_([row.id for row in rows]),
    )).all()) if rows else set()
    return {"items": [_image_dict(row, "comfyui" if row.id in generated_ids else "local") for row in rows]}


@router.post("/assets/{asset_type}/{asset_id}/images", status_code=201)
async def upload_asset_image(
    asset_type: str, asset_id: str, image: UploadFile = File(...), prompt: str = Form(default=""),
    db: Session = Depends(get_db),
):
    if asset_type not in ("character", "scene", "prop"):
        raise ApiError(404, "ASSET_NOT_FOUND")
    asset = _asset_or_404(db, asset_type, asset_id)
    data = await image.read(MAX_REF_BYTES + 1)
    if not data:
        raise ApiError(422, "VALIDATION_ERROR", "图片内容为空")
    if len(data) > MAX_REF_BYTES:
        raise ApiError(413, "PAYLOAD_TOO_LARGE", "单张图片不能超过 25MB")
    mime = sniff_image_mime(data)
    if not mime:
        raise ApiError(422, "REF_IMAGE_UNSUPPORTED", "仅支持 PNG / JPG / WEBP 图片")
    item_id = str(uuid.uuid4())
    folder = ASSET_IMAGE_ROOT / asset.project_id / asset_id
    folder.mkdir(parents=True, exist_ok=True)
    ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}[mime]
    path = folder / f"{item_id}{ext}"
    path.write_bytes(data)
    item = AssetImage(
        id=item_id, project_id=asset.project_id, asset_type=asset_type, asset_id=asset_id,
        original_name=(Path(image.filename or "concept-image").name or "concept-image")[:255],
        stored_path=str(path.resolve()), mime_type=mime, size_bytes=len(data), prompt=prompt[:12000],
    )
    db.add(item)
    db.flush()
    result = _inject_asset_image(db, item)
    db.commit()
    return {**_image_dict(item), **result}


@router.post("/assets/{asset_type}/{asset_id}/images/generate", status_code=202)
def generate_asset_image(
    asset_type: str, asset_id: str, prompt: str = Form(min_length=3, max_length=12000),
    confirm_local_gpu: bool = Form(default=False), db: Session = Depends(get_db),
):
    if asset_type not in ("character", "scene", "prop"):
        raise ApiError(404, "ASSET_NOT_FOUND")
    if not confirm_local_gpu:
        raise ApiError(400, "CONFIRMATION_REQUIRED", "本地生图会占用 GPU；请确认后重试")
    asset = _asset_or_404(db, asset_type, asset_id)
    client = get_client()
    try:
        client.system_stats()
        info = client.object_info()
    except Exception as exc:
        raise ApiError(503, "COMFYUI_OFFLINE", f"无法连接本地 ComfyUI：{str(exc)[:200]}") from exc
    selected_workflow = bool(settings.comfyui_image_workflow_path.strip())
    missing = []
    if not selected_workflow:
        for node_type, (field, filename) in Z_IMAGE_FILES.items():
            choices = (((info.get(node_type) or {}).get("input") or {}).get("required") or {}).get(field, [[]])[0]
            if isinstance(choices, list) and filename not in choices:
                missing.append(filename)
    if missing:
        files = "、".join(missing)
        folders = "；".join(f"{filename} → models/{directory}" for filename, directory in {
            "z_image_turbo_int8_convrot.safetensors": "diffusion_models",
            "qwen_3_4b_fp8_mixed.safetensors": "text_encoders",
            "ae.safetensors": "vae",
        }.items() if filename in missing)
        raise ApiError(
            409, "Z_IMAGE_MODELS_MISSING",
            f"ComfyUI 未识别到 Z-Image-Turbo INT8 所需模型：{files}。请放入 ComfyUI/models 对应目录（{folders}）并刷新模型列表；官方工作流说明：https://docs.comfy.org/zh/tutorials/image/z-image/z-image-turbo",
            details={"missing_files": missing, "directories": {"z_image_turbo_int8_convrot.safetensors": "models/diffusion_models", "qwen_3_4b_fp8_mixed.safetensors": "models/text_encoders", "ae.safetensors": "models/vae"}},
        )
    from app.services.gpu_coordinator import prepare_engine_for_job
    prepare_engine_for_job("comfyui")
    width, height = (768, 1024) if asset_type == "character" else (1024, 768)
    seed = random.randint(1, 2**31 - 1)
    job = AssetImageGenerationJob(
        project_id=asset.project_id, asset_type=asset_type, asset_id=asset_id,
        prompt=prompt, width=width, height=height, seed=seed, status="queued",
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    try:
        response = client.submit_prompt(_image_workflow(prompt, width, height, seed, info), client_id=job.id)
        job.prompt_id = str(response.get("prompt_id", ""))
        job.status = "running" if job.prompt_id else "failed"
        if not job.prompt_id:
            job.error_message = "ComfyUI 未返回 prompt_id。"
            job.finished_at = datetime.now(UTC)
        db.commit()
    except Exception as exc:
        job.status = "failed"
        job.error_message = friendly_comfy_error(str(exc))
        job.finished_at = datetime.now(UTC)
        db.commit()
    return {"job": _job_dict(job)}


@router.get("/asset-image-jobs/{job_id}")
def get_asset_image_job(job_id: str, db: Session = Depends(get_db)):
    job = db.get(AssetImageGenerationJob, job_id)
    if not job:
        raise ApiError(404, "ASSET_IMAGE_JOB_NOT_FOUND")
    image = db.get(AssetImage, job.result_image_id) if job.result_image_id else None
    if job.status in ("queued", "running"):
        job = _refresh_generation_job(db, job, get_client())
        image = db.get(AssetImage, job.result_image_id) if job.result_image_id else None
    return {"job": _job_dict(job, image)}


@router.get("/asset-images/{image_id}/file")
def asset_image_file(image_id: str, db: Session = Depends(get_db)):
    item = db.get(AssetImage, image_id)
    if not item:
        raise ApiError(404, "ASSET_IMAGE_NOT_FOUND")
    path = Path(item.stored_path)
    if not path.is_file():
        raise ApiError(404, "ASSET_IMAGE_FILE_MISSING")
    return FileResponse(path, media_type=item.mime_type, headers={"Cache-Control": "private, max-age=3600"})


def _inject_asset_image(db: Session, item: AssetImage) -> dict:
    """Adopt an asset image for each matching shot, respecting existing references."""
    asset = _asset_or_404(db, item.asset_type, item.asset_id)
    if asset.project_id != item.project_id:
        raise ApiError(409, "ASSET_IMAGE_PROJECT_MISMATCH")
    image_path = Path(item.stored_path)
    if not image_path.is_file():
        raise ApiError(404, "ASSET_IMAGE_FILE_MISSING")

    if item.asset_type == "character":
        shots = db.scalars(select(Shot).join(ShotCharacter, ShotCharacter.shot_id == Shot.id).where(
            Shot.project_id == item.project_id, ShotCharacter.character_id == item.asset_id,
        ).order_by(Shot.order_index)).all()
    elif item.asset_type == "prop":
        shots = db.scalars(select(Shot).join(ShotProp, ShotProp.shot_id == Shot.id).where(
            Shot.project_id == item.project_id, ShotProp.prop_id == item.asset_id,
        ).order_by(Shot.order_index)).all()
    else:
        shots = db.scalars(select(Shot).where(
            Shot.project_id == item.project_id, Shot.scene_id == item.asset_id,
        ).order_by(Shot.order_index)).all()

    injected = 0
    already_present = 0
    skipped_limit = 0
    data = image_path.read_bytes() if shots else b""
    for shot in shots:
        status = inject_image_into_shot(db, item, shot, asset.name, data)
        injected += status == "injected_shots"
        already_present += status == "already_present"
        skipped_limit += status == "skipped_limit"

    item.is_confirmed = 1
    return {
        "matched_shots": len(shots), "injected_shots": injected,
        "already_present": already_present, "skipped_limit": skipped_limit,
    }


@router.post("/asset-images/{image_id}/confirm")
def confirm_asset_image(image_id: str, db: Session = Depends(get_db)):
    item = db.get(AssetImage, image_id)
    if not item:
        raise ApiError(404, "ASSET_IMAGE_NOT_FOUND")
    result = _inject_asset_image(db, item)
    generated = db.scalar(select(AssetImageGenerationJob.id).where(
        AssetImageGenerationJob.result_image_id == item.id,
    ).limit(1))
    db.commit()
    return {"image": _image_dict(item, "comfyui" if generated else "local"), **result}


@router.delete("/asset-images/{image_id}", status_code=204)
def delete_asset_image(image_id: str, db: Session = Depends(get_db)):
    from fastapi import Response
    item = db.get(AssetImage, image_id)
    if not item:
        raise ApiError(404, "ASSET_IMAGE_NOT_FOUND")
    path = Path(item.stored_path)
    db.delete(item)
    db.commit()
    try:
        if path.is_file():
            path.unlink()
    except OSError:
        pass
    return Response(status_code=204)
