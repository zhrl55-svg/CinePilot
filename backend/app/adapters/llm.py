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
        mv_draft = build_mv_storyboard(body, target_count)
        if mv_draft is not None:
            return json.dumps(mv_draft, ensure_ascii=False)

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

    def complete(self, system_prompt: str, user_prompt: str, *, timeout_s: float | None = None) -> str:
        payload = {
            "model": self.model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        req = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s or settings.llm_timeout_s) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            return body["choices"][0]["message"]["content"]
        except TimeoutError as exc:
            raise LLMTimeoutError("LLM 请求超时") from exc
        except urllib.error.URLError as exc:
            reason = redact_secret(str(exc.reason))
            if "timed out" in reason.lower():
                raise LLMTimeoutError("LLM 请求超时") from exc
            raise LLMError(f"LLM 网络错误：{reason}") from exc
        except (KeyError, IndexError, ValueError, TypeError) as exc:
            raise LLMResponseError(f"LLM 返回响应结构无法解析：{type(exc).__name__}") from exc
        except Exception as exc:  # Never leak raw exception strings that might contain API keys
            raise LLMError(f"LLM 请求异常：{redact_secret(str(exc), [self.api_key])}") from exc


def get_llm_provider(name: str | None = None) -> LLMProvider:
    provider_name = (name or settings.llm_provider or "mock").lower()
    if provider_name == "mock":
        return MockLLMProvider()
    if provider_name == "openai_compatible":
        return OpenAICompatibleProvider(settings.llm_base_url, settings.llm_api_key, settings.llm_model)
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
