"""P2 dry-run request preview for external video generation APIs (OFFLINE ONLY).

Hard boundary (do not relax without explicit owner authorization):
- NEVER calls `urllib.request.urlopen`, `requests`, `httpx` or any network client.
- NEVER submits a real generation task (zero billing side effects).
- Returns an HTTP *preview* document (`dry_run: true`, `executed: false`) so creators can copy
  the payload to their own tool or inspect what a future generation gateway would send.
"""
from __future__ import annotations

from typing import Any

from app.db.models import ModelVersion, Shot

DRY_RUN_DEFAULT_BASE_URLS = {
    ("google_gemini", "gemini-omni-1.2-flash"): "https://generativelanguage.googleapis.com/v1beta/interactions",
    ("volcengine_ark", "doubao-seedance-2-0-260128"): "https://ark.cn-beijing.volces.com/api/v3/contents/generations/tasks",
    ("runway", "gen4.5"): "https://api.dev.runwayml.com/v1/text_to_video",
    ("kling", "kling-3.0"): "https://api-singapore.klingai.com/text-to-video/kling-3.0",
    ("openai_sora", "sora-2"): "https://api.openai.com/v1/videos",
}


def build_dry_run_request(model: ModelVersion, shot: Shot, compiled_item: dict, project_name: str = "") -> dict[str, Any]:
    key = (model.provider, model.model_key)
    url = DRY_RUN_DEFAULT_BASE_URLS.get(key)
    suggested = compiled_item.get("suggested_parameters") or {}
    adapter_used = compiled_item.get("adapter_used") or ""

    if model.verification_status == "deprecated":
        return {
            "dry_run": True, "executed": False, "billable": False,
            "executable": False,
            "block_reason": f"模型版本 {model.provider}/{model.model_key} 状态为 deprecated（已停服或官方宣布停止），禁止生成调用请求预览",
            "method": None, "url": None, "headers": {}, "body": None,
        }

    if key == ("google_gemini", "gemini-omni-1.2-flash") and "omni-1.2" in adapter_used:
        # Official REST example: POST https://generativelanguage.googleapis.com/v1beta/interactions?key=$API_KEY
        body = {
            "model": suggested.get("model", "gemini-omni-1.2-flash"),
            "input": compiled_item["positive_prompt"],
            "response_format": suggested.get("response_format") or {"type": "video"},
        }
        headers = {"x-goog-api-key": "<GEMINI_API_KEY_PLACEHOLDER>"}
    elif key == ("volcengine_ark", "doubao-seedance-2-0-260128") and "seedance" in adapter_used:
        body = {
            "model": suggested.get("model", model.model_key),
            "content": suggested.get("content") or [{"type": "text", "text": compiled_item["positive_prompt"]}],
        }
        for k in ("resolution", "ratio", "duration", "generate_audio"):
            if k in suggested:
                body[k] = suggested[k]
        headers = {"Authorization": "Bearer <ARK_API_KEY_PLACEHOLDER>", "Content-Type": "application/json"}
    elif key == ("runway", "gen4.5") and "runway" in adapter_used:
        body = {
            "model": "gen4.5",
            "promptText": compiled_item["positive_prompt"],
            **{k: suggested[k] for k in ("ratio", "duration") if k in suggested},
        }
        headers = {
            "Authorization": "Bearer <RUNWAY_API_KEY_PLACEHOLDER>",
            "Content-Type": "application/json",
            "X-Runway-Version": "2024-11-06",
        }
    elif key == ("kling", "kling-3.0") and "kling" in adapter_used:
        body = {
            "prompt": suggested.get("prompt", compiled_item["positive_prompt"]),
            "settings": suggested.get("settings", {}),
        }
        headers = {"Authorization": "Bearer <KLING_API_KEY_PLACEHOLDER>", "Content-Type": "application/json"}
    else:
        # Unverified / generic models: no real endpoint payload guessed.
        return {
            "dry_run": True, "executed": False, "billable": False,
            "executable": False,
            "block_reason": f"{model.provider}/{model.model_key}（{model.verification_status}）未启用专用 dry-run 请求构造，仅支持导出文本提示词",
            "method": None, "url": None, "headers": {}, "body": {"prompt": compiled_item["positive_prompt"]},
            "reference_note": f"项目：{project_name}",
        }

    warnings = list(compiled_item.get("warnings") or [])
    warnings.insert(0, "这是离线 dry-run 请求预览（未发送任何网络请求、不会扣费）。复制到目标平台执行前请自行核对账户额度与密钥安全。")
    return {
        "dry_run": True, "executed": False, "billable": False,
        "executable": True,  # structurally complete draft only; still never sent by CinePilot MVP
        "method": "POST", "url": url, "headers": headers, "body": body,
        "warnings": warnings,
        "reference_note": f"项目：{project_name} · Shot {shot.id[:8]}",
    }
