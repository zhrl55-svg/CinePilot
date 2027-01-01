"""Extract Character / Scene setting cards from a script or lyrics with the configured LLM.

Used by the "AI 导演 / 剧本" page so creators can generate characters & scenes first (before storyboard
generation). Cards are created through `draft_assets.ensure_draft_assets`, which reuses existing cards
by name and never overwrites manually written descriptions.
"""
from __future__ import annotations

import time
from typing import Any

from app.adapters.llm import LLMConfigError, LLMError, get_effective_llm_settings, get_llm_provider
from app.services.planner import PlannedCharacter, PlannedScene, extract_json

SYSTEM_PROMPT = (
    "你是一位资深电影美术指导与选角导演，擅长从中文剧本/歌词中提炼可跨镜头保持一致的角色与场景设定卡。\n"
    "【要求】\n"
    "1. characters：列出所有有名字或反复出现的人物/动物/主体（MV 意境里的「孤独身影」等也算，给一个简短中文称呼）。"
    "已在项目角色库中的角色必须沿用原名，不要改名或重复创建。"
    "appearance_en / wardrobe_en 用英文写可直接拼进视频提示词的固定外貌与服装"
    "（年龄段、性别、发型发色、脸部特征、体型；服装款式颜色材质）。description 用中文写人设（年龄身份性格）。\n"
    "2. scenes：列出所有主要场景，给简短中文名 name、中文地点 location、中文时间氛围 summary，"
    "environment_en 英文环境描述、lighting_en 英文时间与光线描述；scene_label 用 SC01、SC02 依次编号。\n"
    "3. 只提炼角色与场景设定，不要生成分镜或镜头列表。\n"
    "【输出格式】\n"
    "只输出一个合法 JSON 对象（不要 Markdown 代码围栏、不要任何解释文字）。结构：\n"
    '{"characters": [{"name": "角色中文名", "description": "中文人设（年龄身份性格）", '
    '"appearance_en": "English fixed appearance: age, gender, hair, face, build", '
    '"wardrobe_en": "English fixed outfit: garments, colors, materials"}], '
    '"scenes": [{"scene_label": "SC01", "name": "场景短名", "location": "中文地点", "summary": "中文时间氛围", '
    '"environment_en": "English environment description", "lighting_en": "English time of day and lighting"}]}'
)


def _clean_characters(raw: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    if not isinstance(raw, list):
        return out
    for item in raw[:40]:
        if not isinstance(item, (dict, str)):
            continue
        c = PlannedCharacter.model_validate(item)
        nm = c.name.strip()
        if not nm or nm in seen:
            continue
        seen.add(nm)
        out.append({
            "name": nm, "description": c.description.strip(),
            "appearance_en": c.appearance_en.strip(), "wardrobe_en": c.wardrobe_en.strip(),
        })
    return out[:30]


def _clean_scenes(raw: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if not isinstance(raw, list):
        return out
    for idx, item in enumerate(raw[:60]):
        if not isinstance(item, (dict, str)):
            continue
        s = PlannedScene.model_validate(item)
        out.append({
            "scene_label": s.scene_label.strip() or f"SC{idx + 1:02d}",
            "name": s.name.strip(), "location": s.location.strip(), "summary": s.summary.strip(),
            "environment_en": s.environment_en.strip(), "lighting_en": s.lighting_en.strip(),
        })
    return out


def extract_assets_from_script(
    content: str,
    *,
    existing_context: str = "",
    timeout_s: float | None = None,
    max_retries: int = 1,
) -> dict[str, Any]:
    """Ask the configured OpenAI-compatible LLM for characters & scenes of `content`.

    Raises LLMConfigError when no real LLM is configured, and RuntimeError when the LLM fails or returns
    unusable JSON (the caller turns these into API errors; no fake/mock cards are ever invented).
    """
    eff = get_effective_llm_settings()
    if str(eff.get("provider") or "mock").lower() != "openai_compatible" or not eff.get("base_url"):
        raise LLMConfigError("未配置可用的大语言模型，无法自动生成角色和场景：请先在本页上方的「LLM 设置」中配置 OpenAI 兼容网关或本地 Ollama")
    provider = get_llm_provider("openai_compatible")
    t = timeout_s or max(90.0, float(eff.get("timeout_s") or 60))
    ctx_block = f"【项目已有设定（同名请沿用原名，便于复用已有卡）】\n{existing_context.strip()}\n\n" if existing_context.strip() else ""
    user_prompt = (
        "任务：根据以下剧本/歌词提炼角色与场景设定卡（只要角色和场景，不要分镜）。\n\n"
        f"{ctx_block}"
        f"原始剧本：\n{content.strip()[:20000]}"
    )
    last_error = "未知解析错误"
    for attempt in range(max_retries + 1):
        try:
            raw = provider.complete(SYSTEM_PROMPT, user_prompt, timeout_s=t)
        except LLMError as exc:
            last_error = str(exc)[:300]
            if attempt < max_retries:
                time.sleep(min(0.2, 0.05 * (2 ** attempt)))
                continue
            raise RuntimeError(f"LLM 调用失败（重试 {max_retries} 次后放弃）：{last_error}") from exc
        try:
            obj = extract_json(raw)
            characters = _clean_characters(obj.get("characters"))
            scenes = _clean_scenes(obj.get("scenes"))
            if not characters and not scenes:
                raise ValueError("模型没有识别出任何角色或场景")
            return {"characters": characters, "scenes": scenes}
        except Exception as exc:  # ValueError / ValidationError
            last_error = str(exc).splitlines()[0][:300]
            if attempt < max_retries:
                user_prompt += "\n上次输出未通过校验，请务必只输出包含 characters 与 scenes 的合法 JSON 对象。"
                time.sleep(min(0.2, 0.05 * (2 ** attempt)))
                continue
            raise RuntimeError(f"LLM 角色/场景 JSON 校验失败（重试 {max_retries} 次后放弃）：{last_error}") from exc
    raise RuntimeError(last_error)
