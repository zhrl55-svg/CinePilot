"""LLM configuration and connectivity testing routes (never expose raw API keys)."""
from __future__ import annotations

import time

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.adapters.llm import LLMError, get_effective_llm_settings, get_llm_provider, save_llm_config
from app.api.errors import ApiError
from app.settings import redact_secret

router = APIRouter(prefix="/api/v1")


def _masked_cfg(cfg: dict) -> dict:
    key = cfg.get("api_key") or ""
    hint = f"{key[:3]}…{key[-4:]}" if len(key) >= 8 else ("已设置" if key else "")
    return {
        "provider": cfg.get("provider", "mock"),
        "base_url": cfg.get("base_url", ""),
        "model": cfg.get("model", ""),
        "timeout_s": cfg.get("timeout_s", 30),
        "api_key_configured": bool(key),
        "api_key_hint": hint,
    }


@router.get("/settings/llm")
def get_llm_config():
    return _masked_cfg(get_effective_llm_settings())


class LLMConfigBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str = Field(pattern="^(mock|openai_compatible)$")
    base_url: str = Field(default="", max_length=400)
    model: str = Field(default="", max_length=120)
    api_key: str = Field(default="", max_length=400)
    clear_api_key: bool = False
    timeout_s: float = Field(default=60.0, gt=5, le=600)


@router.put("/settings/llm")
def update_llm_config(payload: LLMConfigBody):
    eff = get_effective_llm_settings()
    new_key = payload.api_key.strip()
    if payload.clear_api_key:
        key_to_save = ""
    elif new_key:
        key_to_save = new_key
    else:
        key_to_save = eff.get("api_key") or ""

    if payload.provider == "openai_compatible":
        if not payload.base_url.strip() or not payload.model.strip():
            raise ApiError(422, "VALIDATION_ERROR", "使用 openai_compatible 时必须填写 Base URL 和模型名称（model）。")
        if not key_to_save:
            # Local Ollama does not check key, allow placeholder 'ollama'
            key_to_save = "ollama"

    cfg = {
        "provider": payload.provider,
        "base_url": payload.base_url.strip(),
        "model": payload.model.strip(),
        "api_key": key_to_save,
        "timeout_s": payload.timeout_s,
    }
    save_llm_config(cfg)
    return {**_masked_cfg(cfg), "message": "已保存大模型设置，后续生成 AI 分镜草稿将使用此配置。"}


class LLMTestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str = Field(pattern="^(mock|openai_compatible)$")
    base_url: str = Field(default="", max_length=400)
    model: str = Field(default="", max_length=120)
    api_key: str = Field(default="", max_length=400)


@router.post("/settings/llm/test")
def test_llm_config(payload: LLMTestBody):
    """Send a tiny real LLM prompt to verify credentials/model connectivity (explicit user action only)."""
    eff = get_effective_llm_settings()
    key = payload.api_key.strip() or (eff.get("api_key") or "")
    override = {
        "provider": payload.provider,
        "base_url": payload.base_url.strip() or eff.get("base_url"),
        "model": payload.model.strip() or eff.get("model"),
        "api_key": key or "ollama",
    }
    t0 = time.monotonic()
    try:
        provider = get_llm_provider(override=payload.provider and override)
        raw = provider.complete(
            "你是分镜助手，只返回 JSON。",
            '请只返回一个 JSON 对象：{"ok": true, "model_note": "一句话说明你是谁"}',
            timeout_s=min(30.0, eff.get("timeout_s") or 30),
        )
        elapsed = round(time.monotonic() - t0, 2)
        return {"ok": True, "latency_s": elapsed, "preview": str(raw)[:300], "message": f"连接成功（耗时 {elapsed}s）"}
    except (LLMError, ApiError) as exc:
        elapsed = round(time.monotonic() - t0, 2)
        return {"ok": False, "latency_s": elapsed, "message": f"连接失败：{redact_secret(str(exc), [key])}"}


class ScriptAssistBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: str = Field(default="generate", pattern="^(generate|optimize)$")
    content_type: str = Field(default="script", pattern="^(lyrics|script|advertisement|custom)$")
    idea: str = Field(default="", max_length=8000)
    existing_text: str = Field(default="", max_length=100000)
    instruction: str = Field(default="", max_length=4000)


@router.post("/script/assist")
def script_assist(payload: ScriptAssistBody):
    """Generate a story/lyric script from an idea, or optimize existing text (LLM when configured)."""
    from app.services.script_writer import assist_script
    from app.settings import redact_secret
    res = assist_script(
        mode=payload.mode, content_type=payload.content_type,
        idea=payload.idea, existing_text=payload.existing_text, instruction=payload.instruction,
    )
    from app.adapters.llm import get_effective_llm_settings as _get_eff
    res["note"] = redact_secret(res.get("note") or "", [_get_eff().get("api_key") or ""])
    return res
