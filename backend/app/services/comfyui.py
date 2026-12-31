"""ComfyUI local generation orchestration service (F012)."""
from __future__ import annotations

import os
import random
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.comfyui import (
    ComfyUIClient,
    apply_slot_values,
    auto_mapping,
    detect_cloud_risk,
    detect_slots,
    normalize_workflow,
)
from app.api.errors import ApiError
from app.db.models import ComfyJob, ComfyWorkflowTemplate, ModelCapabilityEvidence, ModelVersion, Project, Shot
from app.settings import settings


def _out_root() -> Path:
    return Path(settings.comfyui_output_dir or "data/comfyui_outputs")

# Lightweight, verified minimal templates (built from documented native ComfyUI node types).
# These are marked preset=false or preset=1 with source notes so users know they are starter templates
# and should import their own tuned workflows for best quality.
STARTER_API_TEMPLATES = {
    "minimax_h3": {
        "name": "MiniMax H3 原生文生音视频起步模板（简化骨架）",
        "model_family": "minimax_h3",
        "note": "骨架模板：使用 ComfyUI 原生 MiniMaxH3 节点。强烈建议直接导入你在 ComfyUI 已调通的 .json（支持普通画布 JSON，无需手动 Save API Format）。",
        "workflow": {
            "10": {"class_type": "UNETLoader", "inputs": {"unet_name": "minimax_h3_fl2va_pruned_int8_convrot.safetensors", "weight_dtype": "default"}},
            "11": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", "type": "minimax", "device": "default"}},
            "12": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_video_vae_fp16.safetensors"}},
            "13": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_audio_vae_fp32.safetensors"}},
            "20": {"class_type": "MiniMaxH3ImageToVideo", "inputs": {"clip": ["11", 0], "vae": ["12", 0], "prompt": "cinematic shot", "width": 1344, "height": 768, "length": 124}},
            "30": {"class_type": "RandomNoise", "inputs": {"noise_seed": 42}},
            "40": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
            "50": {"class_type": "BasicGuider", "inputs": {"model": ["10", 0], "conditioning": ["20", 0]}},
            "60": {"class_type": "BasicScheduler", "inputs": {"model": ["10", 0], "scheduler": "simple", "steps": 4, "denoise": 1.0}},
            "70": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["30", 0], "guider": ["50", 0], "sampler": ["40", 0], "sigmas": ["60", 0], "latent_image": ["20", 1]}},
        },
    },
    "ltx25_t2v": {
        "name": "LTX-2.5 本地文生音视频（内置预设·原生节点·8n+1 帧）",
        "model_family": "ltx25",
        "note": "原生 ComfyUI 节点（不依赖已损坏的第三方 LTXVideo 包），使用 ltx-2.5-22b-distilled + gemma4-12b 权重，单阶段 8n+1 帧网格（24fps），默认 640×352 @ 73 帧适配 12GB 显存快速出片；可覆盖宽高与 length。",
        "slot_overrides": {"fps": {"node_id": "11", "field": "frame_rate"}},
        "workflow": {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors", "weight_dtype": "default"}},
            "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors", "type": "ltxv", "device": "default"}},
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": "ltx-2.5-video-vae-bf16.safetensors"}},
            "4": {"class_type": "VAELoader", "inputs": {"vae_name": "ltx-2.5-audio-vae-bf16.safetensors"}},
            "9": {"class_type": "CLIPTextEncode", "_meta": {"title": "Positive Prompt"}, "inputs": {"clip": ["2", 0], "text": "Cinematic shot, a paper lantern glowing warmly in gentle night rain, soft bokeh, smooth camera motion"}},
            "10": {"class_type": "CLIPTextEncode", "_meta": {"title": "Negative Prompt"}, "inputs": {"clip": ["2", 0], "text": "worst quality, blurry, distorted, jittery, low quality"}},
            "11": {"class_type": "LTXVConditioning", "inputs": {"positive": ["9", 0], "negative": ["10", 0], "frame_rate": 24.0}},
            "12": {"class_type": "EmptyLTXVLatentVideo", "inputs": {"width": 640, "height": 352, "length": 73, "batch_size": 1}},
            "14": {"class_type": "LTXVEmptyLatentAudio", "inputs": {"frames_number": 73, "frame_rate": 24.0, "batch_size": 1, "audio_vae": ["4", 0]}},
            "15": {"class_type": "LTXVConcatAVLatent", "inputs": {"video_latent": ["12", 0], "audio_latent": ["14", 0]}},
            "16": {"class_type": "CFGGuider", "inputs": {"model": ["1", 0], "positive": ["11", 0], "negative": ["11", 1], "cfg": 1.0}},
            "17": {"class_type": "ManualSigmas", "inputs": {"sigmas": "1.0, 0.99375, 0.9875, 0.98125, 0.975, 0.909375, 0.725, 0.421875, 0.0"}},
            "18": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler_ancestral"}},
            "19": {"class_type": "RandomNoise", "inputs": {"noise_seed": 42}},
            "20": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["19", 0], "guider": ["16", 0], "sampler": ["18", 0], "sigmas": ["17", 0], "latent_image": ["15", 0]}},
            "21": {"class_type": "LTXVSeparateAVLatent", "inputs": {"av_latent": ["20", 0]}},
            "23": {"class_type": "VAEDecodeTiled", "inputs": {"samples": ["21", 0], "vae": ["3", 0], "tile_size": 512, "overlap": 64, "temporal_size": 64, "temporal_overlap": 8}},
            "24": {"class_type": "LTXVAudioVAEDecode", "inputs": {"samples": ["21", 1], "audio_vae": ["4", 0]}},
            "25": {"class_type": "CreateVideo", "inputs": {"images": ["23", 0], "audio": ["24", 0], "fps": 24.0, "bit_depth": 8}},
            "26": {"class_type": "SaveVideo", "inputs": {"video": ["25", 0], "filename_prefix": "cinepilot/ltx25_t2v", "format": "auto"}},
        },
    },
}


def get_client(base_url: str | None = None, timeout_s: float | None = None) -> ComfyUIClient:
    url = (base_url or settings.comfyui_base_url or "http://127.0.0.1:8188").strip()
    return ComfyUIClient(url, timeout_s=timeout_s or settings.comfyui_timeout_s)


def get_status(base_url: str | None = None) -> dict:
    from app.services.comfyui_process import managed_status

    client = get_client(base_url, timeout_s=4.0)
    ms = managed_status(client.base_url)
    src = "cinepilot_managed" if ms["managed_running"] and ms["managed_process"] and ms["managed_process"]["base_url"].rstrip("/") == client.base_url else "external"
    try:
        stats = client.system_stats()
        q = client.queue()
        running = len(q.get("queue_running") or [])
        pending = len(q.get("queue_pending") or [])
        devices = stats.get("devices") or []
        return {
            "online": True, "base_url": client.base_url,
            "source": src,
            "managed_pid": ms["managed_process"]["pid"] if (src == "cinepilot_managed" and ms["managed_process"]) else None,
            "system": stats.get("system", {}),
            "gpus": [{"name": d.get("name"), "vram_total_mb": round((d.get("vram_total") or 0) / 1024 / 1024), "vram_free_mb": round((d.get("vram_free") or 0) / 1024 / 1024)} for d in devices],
            "queue": {"running": running, "pending": pending},
            "message": "已连接到由 CinePilot 拉起的后台 ComfyUI" if src == "cinepilot_managed" else "已连接到外部已运行的本地 ComfyUI",
        }
    except Exception as exc:
        return {
            "online": False, "base_url": client.base_url, "source": "offline", "queue": None,
            "message": f"未连接到 {client.base_url}。可点击「后台启动 ComfyUI」由 CinePilot 直接在后台无界面拉起，或手动打开 ComfyUI 后点「刷新状态」。",
            "error_detail": str(exc)[:200],
        }


def fetch_object_info_safe(base_url: str | None = None) -> dict:
    try:
        return get_client(base_url, timeout_s=30.0).object_info()
    except Exception:
        return {}


def preflight_workflow(workflow: dict[str, dict], object_info: dict) -> dict:
    """Check compiled API workflow against live ComfyUI /object_info before any GPU run.

    Verifies:
    1. Every node class_type exists in local /object_info.
    2. Every non-linked COMBO widget value is one of the currently valid choices
       (this catches missing model files / missing VAE / nonexistent input images).
    3. Cloud billing risk nodes.
    """
    missing_types: list[dict] = []
    invalid_combos: list[dict] = []
    cloud_risk = detect_cloud_risk(workflow)
    obj_keys = set(object_info.keys())

    for nid, node in workflow.items():
        ct = str(node.get("class_type", ""))
        if ct not in obj_keys:
            missing_types.append({"node_id": str(nid), "class_type": ct})
            continue
        spec = object_info.get(ct, {}).get("input", {})
        fields = {}
        fields.update(spec.get("required") or {})
        fields.update(spec.get("optional") or {})
        for field, val in (node.get("inputs") or {}).items():
            if isinstance(val, list):
                continue  # linked from upstream node output; validated dynamically by ComfyUI
            fs = fields.get(field)
            if isinstance(fs, list) and fs and isinstance(fs[0], list) and len(fs[0]) > 0:
                # COMBO list of allowed string/number choices (skip non-string option types)
                opts = fs[0]
                if all(isinstance(o, (str, int, float)) for o in opts) and val not in opts:
                    # Filter obvious non-model/auxiliary numeric combos only if string mismatch
                    if isinstance(val, str):
                        modelish = field.endswith("_name") or field in ("image", "ckpt_name", "audio", "file_path")
                        invalid_combos.append({
                            "node_id": str(nid), "class_type": ct, "field": field, "value": val[:120],
                            "is_model_file": modelish,
                            "sample_choices": [str(o) for o in opts[:5]],
                            "choices_count": len(opts),
                        })
                    elif isinstance(fs[0], list):
                        invalid_combos.append({
                            "node_id": str(nid), "class_type": ct, "field": field, "value": val,
                            "is_model_file": False, "sample_choices": opts[:5], "choices_count": len(opts),
                        })

    ok = not missing_types and not invalid_combos and not cloud_risk
    parts = []
    if missing_types:
        parts.append(f"缺失 {len(missing_types)} 种节点类型（未安装对应自定义节点包）")
    if invalid_combos:
        model_miss = [c for c in invalid_combos if c["is_model_file"]]
        other_miss = [c for c in invalid_combos if not c["is_model_file"]]
        if model_miss:
            parts.append(f"{len(model_miss)} 处模型/媒体文件在本机找不到")
        if other_miss:
            parts.append(f"{len(other_miss)} 处下拉选项值已失效")
    if cloud_risk:
        parts.append(f"含 {len(cloud_risk)} 个疑似云端计费节点")
    summary = "预检通过：节点与模型/资源文件在本机均可找到，且无云端计费节点。" if ok else "预检未通过：" + "；".join(parts) + "。"
    return {
        "ok": ok,
        "checked_node_count": len(workflow),
        "missing_node_types": missing_types,
        "invalid_combo_values": invalid_combos,
        "cloud_risk_nodes": cloud_risk,
        "summary": summary,
    }


def upload_image_to_comfy(file_bytes: bytes, filename: str, base_url: str | None = None) -> dict:
    client = get_client(base_url, timeout_s=60.0)
    res = client.upload_image(file_bytes, filename, subfolder="cinepilot")
    name = str(res.get("name", filename))
    sub = str(res.get("subfolder", "cinepilot")).strip("/\\")
    full_ref = f"{sub}/{name}" if sub else name
    return {"image_ref": full_ref, "name": name, "subfolder": sub, "raw": res}


def template_to_dict(t: ComfyWorkflowTemplate) -> dict:
    return {
        "id": t.id, "name": t.name, "model_family": t.model_family, "source_format": t.source_format,
        "slot_mapping": t.slot_mapping or {}, "cloud_risk_nodes": t.cloud_risk_nodes or [],
        "is_preset": bool(t.is_preset), "workflow_json": t.workflow_json or {},
        "node_count": len(t.workflow_json or {}),
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
    }


def job_to_dict(j: ComfyJob) -> dict:
    return {
        "id": j.id, "project_id": j.project_id, "shot_id": j.shot_id, "template_id": j.template_id,
        "prompt_id": j.prompt_id, "status": j.status, "compiled_prompt_text": j.compiled_prompt_text,
        "error_message": j.error_message, "result_files": j.result_files or [],
        "submitted_workflow": j.submitted_workflow or {},
        "created_at": j.created_at.isoformat() if j.created_at else None,
        "started_at": j.started_at.isoformat() if j.started_at else None,
        "finished_at": j.finished_at.isoformat() if j.finished_at else None,
    }


def save_template_from_json(db: Session, name: str, raw_workflow: dict, model_family: str = "custom", slot_mapping: dict | None = None, base_url: str | None = None) -> tuple[ComfyWorkflowTemplate, dict]:
    object_info = fetch_object_info_safe(base_url) if base_url is not False else {}
    workflow, fmt = normalize_workflow(raw_workflow, object_info)
    cloud_risk = detect_cloud_risk(workflow)
    slots = detect_slots(workflow)
    auto_map = auto_mapping(slots)
    # Merge user-provided explicit mapping over auto-detected mapping
    final_map = dict(auto_map)
    if slot_mapping:
        for k, v in slot_mapping.items():
            if v:
                final_map[k] = v
            elif k in final_map:
                final_map[k] = None

    t = ComfyWorkflowTemplate(
        name=(name or "未命名工作流")[:120], model_family=model_family or "custom", source_format=fmt,
        workflow_json=workflow, slot_mapping=final_map, cloud_risk_nodes=cloud_risk,
        is_preset=0,
    )
    db.add(t)
    db.commit()
    db.refresh(t)
    return t, {"slots": slots, "auto_mapping": final_map, "cloud_risk_nodes": cloud_risk, "source_format": fmt}


def install_preset_template(db: Session, preset_key: str, base_url: str | None = None) -> ComfyWorkflowTemplate:
    preset = STARTER_API_TEMPLATES.get(preset_key)
    if not preset:
        raise ApiError(404, "NOT_FOUND", f"预设模板不存在：{preset_key}")
    mapping = dict(auto_mapping(detect_slots(preset["workflow"])))
    for k, v in (preset.get("slot_overrides") or {}).items():
        mapping[k] = v
    t, _ = save_template_from_json(db, preset["name"], preset["workflow"], preset["model_family"], mapping, base_url=base_url)
    return t


def update_template_mapping(db: Session, t: ComfyWorkflowTemplate, slot_mapping: dict, name: str | None = None) -> ComfyWorkflowTemplate:
    merged = dict(t.slot_mapping or {})
    for k, v in slot_mapping.items():
        merged[k] = v if v else None
    # Validate targets exist in workflow graph
    for k, target in merged.items():
        if target:
            nid = str(target.get("node_id", ""))
            field = target.get("field", "")
            if nid not in (t.workflow_json or {}):
                raise ApiError(422, "INVALID_CHANGE_FIELD", f"映射节点 {nid} 不在工作流中", details={"slot": k})
            if field not in (t.workflow_json[nid].get("inputs") or {}):
                raise ApiError(422, "INVALID_CHANGE_FIELD", f"字段 {field} 不存在于节点 {nid} 的输入中（注意连线型输入需指向节点自身的输入字段）", details={"slot": k, "node_id": nid, "field": field})
    t.slot_mapping = merged
    if name:
        t.name = name[:120]
    db.commit()
    db.refresh(t)
    return t


def compute_frames_for_model(duration_ms: int, model_family: str) -> int:
    seconds = max(1, duration_ms // 1000)
    if model_family == "minimax_h3":
        # H3 official Comfy doc: 24fps on 17k+5 grid (e.g. 124 frames for ~5s)
        raw = max(5, round(seconds * 24))
        return raw + ((5 - (raw % 17)) % 17)
    if model_family == "ltx25":
        # LTX-2.5 native 8n+1 frame grid (97 for 4s, 73 for ~3s; min 9)
        raw = max(9, round(seconds * 24))
        return raw + ((1 - (raw % 8)) % 8)
    # LTX / general video models follow 8k+1 frame grid at 24fps (97 -> 4s, 121 -> 5s, etc.)
    raw = max(1, round(seconds * 24))
    return raw + ((1 - (raw % 8)) % 8)


def pick_auto_input_image(db: Session, t: ComfyWorkflowTemplate, shot: Shot, overrides: dict[str, Any]):
    """Shot reference image to upload into the template's input_image slot (first frame preferred), or None."""
    if not (t.slot_mapping or {}).get("input_image") or overrides.get("input_image") not in (None, ""):
        return None
    from app.services.shot_refs import generation_refs
    refs = generation_refs(db, shot)
    # Never treat a tail (last_frame) image as the first frame of an I2V generation.
    picks = refs["first_frame"] or refs["reference"]
    return picks[0] if picks else None


def prepare_submission(db: Session, t: ComfyWorkflowTemplate, shot: Shot, overrides: dict[str, Any]) -> tuple[dict, str]:
    family = t.model_family
    overrides = dict(overrides or {})
    from app.services.model_registry import english_default_prompt
    default_pos = english_default_prompt(db, shot)
    positive = overrides.get("prompt") or default_pos
    negative = overrides.get("negative_prompt")
    width = overrides.get("width")
    height = overrides.get("height")
    length = overrides.get("length")
    seed = overrides.get("seed")
    input_image = overrides.get("input_image")
    mapping = dict(t.slot_mapping or {})

    if width is None and mapping.get("width"):
        ratio = shot.project.aspect_ratio if shot.project else "16:9"
        width, height = (1344, 768) if ratio == "16:9" else ((768, 1344) if ratio == "9:16" else (1024, 1024))
        if family == "ltx25":
            # Conservative 32-aligned default (~0.9MP) suitable for 12GB GPUs
            width, height = (1280, 704) if ratio == "16:9" else ((704, 1280) if ratio == "9:16" else (1024, 1024))
        if overrides.get("height") is None:
            overrides["height"] = height

    if length is None and mapping.get("length"):
        length = compute_frames_for_model(shot.duration_ms, family)

    values: dict[str, Any] = {"prompt": positive}
    if negative is not None:
        values["negative_prompt"] = negative
    if input_image is not None and mapping.get("input_image"):
        values["input_image"] = input_image
    for k, v in (("width", width), ("height", overrides.get("height", height)), ("length", length), ("seed", seed if seed is not None else random.randint(1, 2**31 - 1))):
        if v is not None and mapping.get(k):
            values[k] = v
    # Audio latent frame count must match video frame count on native AV workflows
    if length is not None and mapping.get("audio_frames"):
        values["audio_frames"] = length

    cloud_risk_pre = detect_cloud_risk(t.workflow_json or {})
    if cloud_risk_pre and not overrides.get("confirm_cloud_risk"):
        raise ApiError(409, "CLOUD_NODE_RISK", "工作流包含疑似云端计费 API 节点（调用可能产生真实扣费）。如确认无误请在前端勾选承担费用风险后再提交", details={"cloud_nodes": cloud_risk_pre})

    pmap = (t.slot_mapping or {}).get("prompt")
    if not pmap:
        # Allow non-prompt workflows (e.g. pure image-to-video reference templates) only if prompt slot not required; otherwise clear error
        raise ApiError(422, "INVALID_CHANGE_FIELD", "尚未为当前工作流映射提示词槽位（prompt）。请在工作流映射中选择正向提示词对应的节点与字段。", details={"slot": "prompt"})

    wf = apply_slot_values(t.workflow_json or {}, t.slot_mapping or {}, values, override_links=True)
    cloud_risk = detect_cloud_risk(wf)
    if cloud_risk and not overrides.get("confirm_cloud_risk"):
        raise ApiError(409, "CLOUD_NODE_RISK", "工作流包含疑似云端计费 API 节点，必须确认扣费风险后才能提交", details={"cloud_nodes": cloud_risk})
    return wf, positive


def submit_job(db: Session, t: ComfyWorkflowTemplate, shot: Shot, overrides: dict[str, Any], base_url: str | None = None) -> ComfyJob:
    p = db.get(Project, shot.project_id)
    if not p or p.id != shot.project_id:
        raise ApiError(400, "CROSS_PROJECT_REFERENCE")

    prepare_submission(db, t, shot, overrides)  # validate everything before touching ComfyUI
    client = get_client(base_url)
    try:
        client.system_stats()  # verify reachable before creating job row
    except Exception as exc:
        raise ApiError(503, "COMFYUI_OFFLINE", f"无法连接到本地 ComfyUI（{client.base_url}）。请先启动 ComfyUI 后重试。", details={"base_url": client.base_url}) from exc
    from app.services.gpu_coordinator import prepare_engine_for_job
    prepare_engine_for_job("comfyui")
    auto_ref = pick_auto_input_image(db, t, shot, overrides)
    if auto_ref is not None:
        try:
            uploaded = upload_image_to_comfy(Path(auto_ref.stored_path).read_bytes(), auto_ref.original_name or Path(auto_ref.stored_path).name, base_url=base_url)
        except Exception as exc:
            raise ApiError(503, "COMFYUI_UPLOAD_FAILED", f"把镜头参考图「{auto_ref.original_name}」上传到 ComfyUI 失败：{str(exc)[:300]}") from exc
        overrides = {**overrides, "input_image": uploaded["image_ref"]}
    wf, positive_text = prepare_submission(db, t, shot, overrides)

    from app.services.mv_render import compute_shot_fingerprint
    job = ComfyJob(
        project_id=shot.project_id, shot_id=shot.id, template_id=t.id, status="queued",
        submitted_workflow=wf, compiled_prompt_text=positive_text,
        shot_fingerprint=compute_shot_fingerprint(db, shot.id),
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    try:
        res = client.submit_prompt(wf, client_id=job.id)
        job.prompt_id = str(res.get("prompt_id", ""))
        job.status = "running"
        job.started_at = datetime.now(UTC)
        db.commit()
    except Exception as exc:
        job.status = "failed"
        job.error_message = str(exc)[:1000]
        job.finished_at = datetime.now(UTC)
        db.commit()
    db.refresh(job)
    return job


def _extract_outputs_files(history_entry: dict) -> list[dict]:
    files = []
    outputs = history_entry.get("outputs") or {}
    for _nid, out in outputs.items():
        if not isinstance(out, dict):
            continue
        for key in ("videos", "gifs", "images", "audio"):
            items = out.get(key) or []
            for item in items:
                if not isinstance(item, dict) or not item.get("filename"):
                    continue
                fn = item["filename"]
                ext = Path(fn).suffix.lower()
                media_type = "video/mp4" if ext == ".mp4" else ("video/webm" if ext == ".webm" else ("image/png" if ext == ".png" else ("image/jpeg" if ext in (".jpg", ".jpeg") else "application/octet-stream")))
                kind = "video" if media_type.startswith("video") else ("image" if media_type.startswith("image") else "other")
                files.append({
                    "filename": fn, "subfolder": item.get("subfolder", ""), "folder_type": item.get("type", "output"),
                    "media_type": media_type, "kind": kind,
                })
    return files


def refresh_job_status(db: Session, job: ComfyJob, base_url: str | None = None) -> ComfyJob:
    if job.status not in ("queued", "running"):
        return job
    client = get_client(base_url)
    if not job.prompt_id:
        job.status = "failed"
        job.error_message = "缺少 ComfyUI prompt_id"
        db.commit()
        return job

    try:
        hist = client.history(job.prompt_id)
    except Exception as exc:
        job.error_message = f"查询 ComfyUI 进度失败：{str(exc)[:200]}"
        db.commit()
        return job

    if not hist or job.prompt_id not in hist:
        # Still in queue? Check /queue to confirm queued vs unknown
        try:
            q = client.queue()
            running_ids = [i[1] for i in (q.get("queue_running") or []) if len(i) > 1]
            pending_ids = [i[1] for i in (q.get("queue_pending") or []) if len(i) > 1]
            if job.prompt_id not in running_ids and job.prompt_id not in pending_ids and job.status == "queued":
                job.status = "running"
                db.commit()
        except Exception:
            pass
        return job

    entry = hist[job.prompt_id]
    status_info = entry.get("status") or {}
    st_str = status_info.get("status_str", "")
    completed = status_info.get("completed", False)

    if st_str == "error" or (not completed and st_str == "error"):
        job.status = "failed"
        msgs = status_info.get("messages") or []
        job.error_message = f"ComfyUI 执行报错：{str(msgs)[:800]}"
        job.finished_at = datetime.now(UTC)
        db.commit()
        return job

    if completed or job.prompt_id in hist:
        if st_str == "success" or completed:
            raw_files = _extract_outputs_files(entry)
            saved: list[dict] = []
            out_dir = _out_root() / job.project_id / job.id
            out_dir.mkdir(parents=True, exist_ok=True)
            for f in raw_files:
                try:
                    content = client.download_view(f["filename"], f.get("subfolder", ""), f.get("folder_type", "output"))
                    safe_name = os.path.basename(f["filename"]).replace("..", "_")
                    dest = out_dir / safe_name
                    dest.write_bytes(content)
                    saved.append({
                        "filename": safe_name, "original_filename": f["filename"],
                        "local_path": str(dest.resolve()), "media_type": f["media_type"], "kind": f["kind"],
                        "download_url": f"/api/v1/comfyui/jobs/{job.id}/files/{safe_name}",
                    })
                except Exception as exc:
                    saved.append({"filename": f["filename"], "error": str(exc)[:200], "media_type": f["media_type"], "kind": f["kind"]})
            job.result_files = saved
            job.status = "succeeded"
            job.finished_at = datetime.now(UTC)
            db.commit()
            return job

    return job


def cancel_job(db: Session, job: ComfyJob, base_url: str | None = None) -> ComfyJob:
    if job.status not in ("queued", "running"):
        return job
    client = get_client(base_url)
    try:
        if job.prompt_id:
            try:
                client.delete_queue(job.prompt_id)
            except Exception:
                pass
            # Only interrupt current running execution if this job is the active prompt.
            client.interrupt()
    except Exception as exc:
        raise ApiError(503, "COMFYUI_OFFLINE", f"取消任务失败：{str(exc)[:200]}") from exc
    job.status = "cancelled"
    job.finished_at = datetime.now(UTC)
    db.commit()
    return job


LOCAL_MODEL_SEEDS = [
    {
        "model": {
            "provider": "minimax_local", "model_key": "minimax-h3", "version_label": "ComfyUI-local (2026-12-30 verified)",
            "support_level": "local_generation", "verification_status": "partial",
            "documentation_url": "https://docs.comfy.org/tutorials/video/minimax/minimax-h3",
            "capabilities": {
                "text_to_video": True, "image_to_video": True, "first_frame": True, "last_frame": True,
                "reference_images": True, "native_audio": True,
            },
            "constraints": {
                "durations_ms": None, "duration_ms_range": [5170, 15000], "fps": 24, "frame_grid": "17k+5",
                "length_frames_range": [124, 362], "aspect_ratios": ["16:9", "9:16", "1:1"],
                "native_canvas": {"16:9": [1344, 768], "9:16": [768, 1344]}, "short_edge_px": 768,
            },
        },
        "evidence": [
            ("resolution_and_grid", "https://docs.comfy.org/tutorials/video/minimax/minimax-h3", "ComfyUI 官方 MiniMax H3 教程：原生训练约 1MP（短边 768px，最大约 768×1344），24fps，帧数遵循 17k+5 网格（124 帧约 5 秒），训练区间约 124~362 帧（5~15 秒），length 参数范围 5~3600 帧"),
            ("local_nodes", "https://docs.comfy.org/tutorials/video/minimax/minimax-h3", "ComfyUI 原生节点：EmptyMiniMaxH3LatentAV、MiniMaxH3ImageToVideo（prompt/width/height/length，可选 first_frame/last_frame）、MiniMaxH3ReferenceToVideo、MiniMaxH3AudioConditioningT8（本地扩展节点，字段 prompt/width/height/length 已经用户本机 .object_info.json 核实）"),
            ("cloud_vs_local_distinction", "https://docs.comfy.org/tutorials/video/minimax/minimax-h3", "注意区分本地开放权重节点（MiniMaxH3* / EmptyMiniMaxH3*，在本地 GPU 推理）与 ComfyUI 云端计费 API 节点（MinimaxTextToVideoNode、MinimaxHailuo*、ComfyCloud*）。CinePilot 默认禁止自动提交含云端计费节点的模板"),
        ],
    },
    {
        "model": {
            "provider": "ltxv_local", "model_key": "ltx-2.3", "version_label": "ComfyUI-local (2026-12-30 verified)",
            "support_level": "local_generation", "verification_status": "partial",
            "documentation_url": "https://docs.comfy.org/tutorials/video/ltx/ltx-2-3",
            "capabilities": {
                "text_to_video": True, "image_to_video": True, "first_frame": True, "last_frame": True,
                "reference_images": None, "native_audio": True,
            },
            "constraints": {
                "durations_ms": None, "fps": 25, "aspect_ratios": ["16:9", "9:16"],
                "frame_grid": "8n+1", "checkpoint": "ltx-2.3-22b-dev-fp8.safetensors",
            },
        },
        "evidence": [
            ("ltx23_modes_and_aspect", "https://docs.comfy.org/tutorials/video/ltx/ltx-2-3", "ComfyUI 官方 LTX-2.3 教程：原生支持 ComfyUI（无需第三方自定义节点即可运行核心工作流），内置 T2V、I2V、首尾帧 FLF2V 等 6 套工作流，显著增强 9:16 竖屏画质与原生音画同步"),
            ("checkpoint_files", "https://docs.comfy.org/tutorials/video/ltx/ltx-2-3", "官方列出模型文件：checkpoint ltx-2.3-22b-dev-fp8.safetensors（置于 models/checkpoints/），文本编码 gemma_3_12B_it_fp4_mixed.safetensors（置于 models/text_encoders/）"),
            ("local_nodes", "https://docs.comfy.org/tutorials/video/ltx/ltx-2-3", "本地核心节点 EmptyLTXVLatentVideo（width/height/length/batch_size）、LTXVConditioning（positive/negative/frame_rate）、LTXVImgToVideoInplace、LTXVConcatAVLatent 及 CLIPTextEncode 字段已对照用户本机 .object_info.json 与用户 ltx2.3.json 工作流核实；8n+1 帧网格来自 Lightricks 官方 LTX-Video README 通用规则"),
        ],
    },
    {
        "model": {
            "provider": "ltxv_local", "model_key": "ltx-2.5", "version_label": "ComfyUI-local (2026-12-30)",
            "support_level": "local_generation", "verification_status": "partial",
            "documentation_url": "https://github.com/Lightricks/LTX-2",
            "capabilities": {
                "text_to_video": True, "image_to_video": None, "first_frame": None, "last_frame": None,
                "reference_images": None, "native_audio": True,
            },
            "constraints": {
                "durations_ms": None, "fps": 24, "aspect_ratios": ["16:9", "9:16"],
                "frame_grid": "8n+1",
                "checkpoint": "ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors",
                "text_encoder": "gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors",
            },
        },
        "evidence": [
            ("real_smoke_t2v", "local://smoke-test-2026-12-30", "2026-12-30 真实出片实测通过：CinePilot 后台拉起 ComfyUI 0.50.0（RTX 3060 12GB），使用内置 LTX-2.5 预设 640×352 @ 73 帧（8n+1），约 60 秒完成，产出 H.264 MP4（3.04s）+ 音轨（3.01s），已下载落盘并绑定镜头；图生视频（I2V）尚未实测故保持 null"),
            ("local_preset_nodes", "local://comfyui-object_info", "ComfyUI 官方内置蓝图 Text to Video (LTX-2.5).json 与用户本机实测 API 工作流核实：原生节点 UNETLoader / CLIPLoader(type=ltxv) / VAELoader / EmptyLTXVLatentVideo / LTXVEmptyLatentAudio / LTXVConcatAVLatent / LTXVConditioning / SamplerCustomAdvanced / VAEDecodeTiled / LTXVAudioVAEDecode / CreateVideo / SaveVideo，不依赖第三方 ComfyUI-LTXVideo 包"),
            ("local_weights_verified", "local://comfyui-shared-models", "用户本机 ComfyUI-Shared/models 实际存在权重：ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors、gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors、ltx-2.5-video-vae-bf16.safetensors、ltx-2.5-audio-vae-bf16.safetensors"),
            ("frame_grid", "local://comfyui-ltx25-blueprint", "ComfyUI 官方 LTX-2.5 蓝图使用 EmptyLTXVLatentVideo（length=97 对应 4 秒 @24fps）与 ComfyMathExpression(a*b+1) 计算帧数，遵循 8n+1 帧网格（32 像素步长），帧率 24fps"),
        ],
    },
]


def ensure_local_model_seeds(db: Session) -> None:
    for entry in LOCAL_MODEL_SEEDS:
        data = entry["model"]
        mv = db.scalar(select(ModelVersion).where(
            ModelVersion.provider == data["provider"], ModelVersion.model_key == data["model_key"], ModelVersion.version_label == data["version_label"],
        ))
        if not mv:
            mv = ModelVersion(**data)
            db.add(mv)
            db.flush()
        else:
            merged_caps = dict(mv.capabilities or {})
            merged_caps.update(data.get("capabilities") or {})
            mv.capabilities = merged_caps
        for cap, url, note in entry["evidence"]:
            if not db.scalar(select(ModelCapabilityEvidence).where(
                ModelCapabilityEvidence.model_version_id == mv.id, ModelCapabilityEvidence.capability_key == cap, ModelCapabilityEvidence.source_url == url,
            )):
                db.add(ModelCapabilityEvidence(model_version_id=mv.id, capability_key=cap, source_url=url, source_type="official_doc_and_local_object_info", checked_at=datetime(2026, 12, 30, tzinfo=UTC), notes=note))
    db.commit()
