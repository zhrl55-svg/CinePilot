"""LLM Provider abstraction (T203): protocol, deterministic local Mock, OpenAI-compatible HTTP provider.

Security & cost policy:
- Default provider is always `mock` (zero network calls, zero cost).
- `openai_compatible` provider is only instantiated when explicitly selected AND `LLM_API_KEY` + `LLM_BASE_URL` are set.
- API keys are never logged or included in raised error messages (always passed through `redact_secret`).
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Protocol

from app.settings import redact_secret, settings


class LLMError(Exception):
    code = "LLM_ERROR"


class LLMTimeoutError(LLMError):
    code = "LLM_TIMEOUT"


class LLMResponseError(LLMError):
    code = "LLM_INVALID_JSON"


class LLMConfigError(LLMError):
    code = "LLM_CONFIG_MISSING"


class LLMProvider(Protocol):
    name: str

    def complete(self, system_prompt: str, user_prompt: str, *, timeout_s: float | None = None) -> str:
        """Return raw model text (expected to contain a JSON storyboard object)."""


class MockLLMProvider:
    """Deterministic local planner simulating layered story -> scenes -> shot planning.

    Test/failure-injection markers (for T503 deterministic tests, never triggered by normal prose):
    - `[[MOCK_INVALID_JSON]]`  -> always returns malformed JSON (triggers retries then failure)
    - `[[MOCK_FLAKY_JSON]]`    -> first call returns malformed JSON, second call returns valid JSON
    - `[[MOCK_TIMEOUT]]`       -> raises LLMTimeoutError (triggers retry then failure)
    - `[[MOCK_SLOW]]`          -> sleeps briefly to allow job cancellation checks
    """
    name = "mock"

    def __init__(self) -> None:
        self._calls: dict[str, int] = {}

    def complete(self, system_prompt: str, user_prompt: str, *, timeout_s: float | None = None) -> str:
        if "[[MOCK_TIMEOUT]]" in user_prompt:
            raise LLMTimeoutError("模拟 LLM 调用超时")
        if "[[MOCK_INVALID_JSON]]" in user_prompt:
            return "```json\n{ broken json: not closed"
        if "[[MOCK_FLAKY_JSON]]" in user_prompt:
            n = self._calls.get("flaky", 0)
            self._calls["flaky"] = n + 1
            if n == 0:
                return "not-json at all"
        if "[[MOCK_SLOW]]" in user_prompt:
            time.sleep(0.15)

        clean_text = re.sub(r"\[\[MOCK_[A-Z_]+\]\]", "", user_prompt).strip()
        # Strip the task wrapper header we prepend in prompts, leaving the actual script body.
        marker = "原始剧本：\n"
        body = clean_text.split(marker, 1)[-1].strip()

        target_count = 8
        m = re.search(r"目标镜头数[:：]\s*(\d+)", clean_text)
        if m:
            target_count = max(1, min(100, int(m.group(1))))

        from app.services.mv_storyboard import build_mv_storyboard
        from app.services.script_storyboard import build_script_storyboard

        # Prefer narrative script/dialogue planner when dialogue or multi-scene screenplay structure is present
        if "【" in user_prompt or "视觉圣经" in user_prompt:
            # Clean context sections from body before passing to heuristic parsers
            body_main = body.split("原始剧本：\n")[-1].strip() if "原始剧本：\n" in body else body
        else:
            body_main = body

        has_dlg_or_scene = bool(re.search(r"[一-龥]{2,4}(?:说|道|问|答|喊|开口)?[:：]", body_main)) or bool(re.search(r"第[一二三四五六七八九十0-9]+[场幕]|内景|外景", body_main))
        if has_dlg_or_scene:
            sc_draft = build_script_storyboard(body_main, target_count)
            if sc_draft is not None:
                return json.dumps(sc_draft, ensure_ascii=False)

        mv_draft = build_mv_storyboard(body_main, target_count)
        if mv_draft is not None:
            return json.dumps(mv_draft, ensure_ascii=False)

        # Also fall back to script planner for non-lyric prose with multiple actions
        sc_draft = build_script_storyboard(body_main, target_count)
        if sc_draft is not None:
            return json.dumps(sc_draft, ensure_ascii=False)

        sentences = [s.strip() for s in re.split(r"[\n。！？!?；;]+", body) if len(s.strip()) >= 1]
        if not sentences:
            sentences = [body or "人物望向远方"]

        # Layer 1 (story summary) -> Layer 2 (scene buckets) -> Layer 3 (shots)
        scenes = []
        bucket_size = max(1, len(sentences) // 3)
        for idx in range(0, len(sentences), bucket_size):
            chunk = sentences[idx:idx + bucket_size]
            scenes.append({"summary": chunk[0][:40], "lines": chunk})

        sizes = ["wide", "medium", "close_up", "extreme_wide", "medium", "close_up"]
        angles = ["eye_level", "low_angle", "high_angle", "eye_level"]
        motions = ["dolly_in", "pan", "static", "tracking", "dolly_out", "handheld"]

        shots = []
        for i in range(target_count):
            sentence = sentences[i % len(sentences)]
            scene_idx = min(len(scenes) - 1, i * len(scenes) // max(1, target_count))
            shots.append({
                "scene_label": f"SC{scene_idx + 1:02d}",
                "shot_size": sizes[i % len(sizes)],
                "camera_angle": angles[i % len(angles)],
                "camera_motion": motions[i % len(motions)],
                "action": sentence,
                "narrative_purpose": f"推进情节第{i + 1}拍：{scenes[scene_idx]['summary'][:20]}",
            })

        return json.dumps({
            "story_summary": (sentences[0] + " 等情节展开")[:200],
            "scenes": [{"scene_label": f"SC{k + 1:02d}", "summary": sc["summary"]} for k, sc in enumerate(scenes)],
            "shots": shots,
        }, ensure_ascii=False)


class OpenAICompatibleProvider:
    """HTTP client for an OpenAI-compatible /chat/completions endpoint using stdlib urllib.

    Never invoked in tests or by default. Instantiated only via explicit factory configuration.
    """
    name = "openai_compatible"

    def __init__(self, base_url: str, api_key: str, model: str) -> None:
        if not base_url or not api_key or not model:
            raise LLMConfigError("OpenAI 兼容 Provider 需要 LLM_BASE_URL、LLM_API_KEY、LLM_MODEL 全部配置后才可启用")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model

    def _send_chat(self, payload: dict, timeout_s: float | None) -> dict:
        req = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_s or settings.llm_timeout_s) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _chat(self, payload: dict, timeout_s: float | None) -> str:
        """Send a chat payload, degrading optional parameters when a server rejects them."""
        try:
            for _ in range(3):
                try:
                    body = self._send_chat(payload, timeout_s)
                    break
                except urllib.error.HTTPError as exc:
                    err_body = exc.read().decode("utf-8", "replace")[:500]
                    low = err_body.lower()
                    # Local servers (Ollama/LM Studio/llama.cpp) or reasoning-only models may reject response_format or temperature
                    if exc.code == 400 and (
                        "response_format" in payload and ("response_format" in low or "json_object" in low or "grammar" in low)
                    ):
                        payload.pop("response_format", None)
                        continue
                    if exc.code == 400 and "temperature" in low and "temperature" in payload:
                        payload.pop("temperature", None)
                        continue
                    detail = redact_secret(err_body, [self.api_key]).replace("\n", " ")[:300]
                    raise LLMError(f"LLM API 返回 HTTP {exc.code}：{detail}") from exc
            else:  # pragma: no cover - defensive fallback after max degradations
                raise LLMError("LLM 请求参数不被服务端接受（已尝试降级 response_format / temperature）")
            return body["choices"][0]["message"]["content"]
        except TimeoutError as exc:
            raise LLMTimeoutError("LLM 请求超时（模型推理较慢或网络不通，可调大 LLM_TIMEOUT_S）") from exc
        except urllib.error.URLError as exc:
            reason = redact_secret(str(exc.reason), [self.api_key])
            if "timed out" in reason.lower():
                raise LLMTimeoutError("LLM 请求超时") from exc
            raise LLMError(f"LLM 网络连接失败（{self.base_url}）：{reason}") from exc
        except LLMError:
            raise
        except (KeyError, IndexError, ValueError, TypeError) as exc:
            raise LLMResponseError(f"LLM 返回响应结构无法解析：{type(exc).__name__}") from exc
        except Exception as exc:  # Never leak raw exception strings that might contain API keys
            raise LLMError(f"LLM 请求异常：{redact_secret(str(exc), [self.api_key])}") from exc

    def complete(self, system_prompt: str, user_prompt: str, *, timeout_s: float | None = None) -> str:
        payload: dict = {
            "model": self.model,
            "temperature": 0.35,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        return self._chat(payload, timeout_s)

    def complete_text(self, system_prompt: str, user_prompt: str, *, timeout_s: float | None = None, temperature: float = 0.2) -> str:
        """Plain-text completion without forcing JSON response_format (translations, prompt rewriting)."""
        payload: dict = {
            "model": self.model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        return self._chat(payload, timeout_s)

    def complete_vision(self, system_prompt: str, user_text: str, image_data_url: str, *, timeout_s: float | None = None) -> str:
        """Multimodal call: one text instruction + one image (base64 data URI) to an OpenAI-compatible gateway."""
        payload: dict = {
            "model": self.model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": [
                    {"type": "text", "text": user_text},
                    {"type": "image_url", "image_url": {"url": image_data_url}},
                ]},
            ],
        }
        return self._chat(payload, timeout_s)


def get_llm_provider(name: str | None = None, *, override: dict | None = None) -> LLMProvider:
    eff = get_effective_llm_settings()
    if override:
        eff = {**eff, **{k: v for k, v in override.items() if v is not None}}
    provider_name = (name or eff["provider"] or "mock").lower()
    if provider_name == "mock":
        return MockLLMProvider()
    if provider_name == "openai_compatible":
        return OpenAICompatibleProvider(eff["base_url"], eff["api_key"], eff["model"])
    raise LLMConfigError(f"不支持的 LLM Provider：{provider_name}")


def call_with_retry(provider: LLMProvider, system_prompt: str, user_prompt: str, *, timeout_s: float | None = None, max_retries: int = 2) -> str:
    last_err: LLMError | None = None
    for attempt in range(max_retries + 1):
        try:
            return provider.complete(system_prompt, user_prompt, timeout_s=timeout_s)
        except LLMError as exc:
            last_err = exc
            # Do not sleep long in local tests; short backoff only for retryable conditions.
            if attempt < max_retries:
                time.sleep(min(0.2, 0.05 * (2 ** attempt)))
            continue
    assert last_err is not None
    raise last_err


LLM_CONFIG_FILENAME = "llm_config.json"


def _llm_config_path():
    from pathlib import Path
    return Path(__file__).resolve().parents[2] / "data" / LLM_CONFIG_FILENAME


def load_saved_llm_config() -> dict:
    p = _llm_config_path()
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def get_effective_llm_settings() -> dict:
    saved = load_saved_llm_config()
    return {
        "provider": str(saved.get("provider") or settings.llm_provider or "mock"),
        "base_url": str(saved.get("base_url") if saved.get("base_url") is not None else settings.llm_base_url),
        "api_key": str(saved.get("api_key") if saved.get("api_key") is not None else settings.llm_api_key),
        "model": str(saved.get("model") if saved.get("model") is not None else settings.llm_model),
        "timeout_s": float(saved.get("timeout_s") or settings.llm_timeout_s or 30),
    }


def save_llm_config(cfg: dict) -> None:
    import os
    p = _llm_config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
