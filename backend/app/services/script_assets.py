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
    "appearance_en / wardrobe_en 仍只写简洁固定事实，供视频提示词沿用。另必须生成 image_prompt_en，严格按以下英文分栏结构逐行书写："
    "Character ID: CHAR-001；Character Name；Age / Facial Age；Height / Body Proportions；Face / Features / Skin Tone；Hair；Clothing；Accessories；Overall Presence；Visual Style；"
    "Reference Image Composition；Negative Constraints。编号按角色列表顺序填写，程序之后会按项目资产库校正编号。"
    "必须表达单个角色、完整全身、服装/发型/配饰清晰、正面四分之三视角、自然站姿、纯色浅灰影棚背景、柔和均匀照明；明确排除其他人物、文字、水印和拼版。"
    "只从剧本可确认的信息推导。不得增加剧本没有的服饰、配饰或装饰；未说明的字段写 Not specified in source; do not invent，不要擅自补造。description 只写中文人物身份性格。\n"
    "2. scenes：列出所有主要场景，给简短中文名 name、中文地点 location、中文时间氛围 summary，"
    "environment_en / lighting_en 仍只写简洁固定事实。另必须生成 image_prompt_en，严格按以下英文分栏结构逐行书写："
    "Scene ID: SCENE-001；Scene Name；Space Type；Architecture；Spatial Layout；Fixed Objects；Main Palette；Lighting；Time；Camera Viewpoint；Visual Style；Negative Constraints。"
    "编号按场景列表顺序填写，程序之后会按项目资产库校正编号。优先无人完整环境图，空间结构清楚；摄影机观察方向明确；固定家具/门窗/装饰按剧本给出并保持位置，不得添加剧本未提及物件；禁止多场景拼接。"
    "不得加入与剧本冲突的时代或建筑元素；不能只写场景名或剧情摘要。scene_label 保持 SC01、SC02 这样的镜头绑定标签，不要改成资产编号。\n"
    "3. props：提取剧本中反复出现或影响动作的道具，使用中文 name、description 和英文 image_prompt_en。"
    "英文提示词逐行写 Prop Name、Object Type、Shape、Dimensions / Proportions、Material、Color、Fixed Details、Visual Style、Reference Composition、Negative Constraints。"
    "单件道具完整展示，浅灰影棚背景，柔和均匀光，不添加剧本没有的部件、人物、文字或水印。\n"
    "4. 只提炼角色、场景与道具设定，不要生成分镜或镜头列表。\n"
    "【输出格式】\n"
    "只输出一个合法 JSON 对象（不要 Markdown 代码围栏、不要任何解释文字）。结构：\n"
    '{"characters": [{"name": "角色中文名", "description": "中文人设（年龄身份性格）", '
    '"appearance_en": "concise English fixed appearance facts", "wardrobe_en": "concise English outfit facts", '
    '"image_prompt_en": "Character ID: CHAR-001\\nCharacter Name: ...\\nAge / Facial Age: ...\\nHeight / Body Proportions: ...\\nFace / Features / Skin Tone: ...\\nHair: ...\\nClothing: ...\\nAccessories: ...\\nOverall Presence: ...\\nVisual Style: ...\\nReference Image Composition: single full-body subject, front three-quarter view, natural standing pose, plain light-gray studio background, soft even lighting\\nNegative Constraints: no other people, no text, no watermark, no collage; do not invent unspecified details"}], '
    '"scenes": [{"scene_label": "SC01", "name": "场景短名", "location": "中文地点", "summary": "中文时间氛围", '
    '"environment_en": "concise English environment facts", "lighting_en": "concise English lighting facts", '
    '"image_prompt_en": "Scene ID: SCENE-001\\nScene Name: ...\\nSpace Type: ...\\nArchitecture: ...\\nSpatial Layout: ...\\nFixed Objects: ...\\nMain Palette: ...\\nLighting: ...\\nTime: ...\\nCamera Viewpoint: ...\\nVisual Style: ...\\nNegative Constraints: no people, no extra props, no collage, no text or watermark"}], '
    '"props": [{"name": "道具中文名", "description": "中文说明", "image_prompt_en": "Prop Name: ...\\nObject Type: ...\\nShape: ...\\nDimensions / Proportions: ...\\nMaterial: ...\\nColor: ...\\nFixed Details: ...\\nVisual Style: ...\\nReference Composition: single object on plain light gray background, soft lighting\\nNegative Constraints: no people, no text, no watermark"}]}'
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
            "image_prompt_en": c.image_prompt_en.strip(),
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
            "image_prompt_en": s.image_prompt_en.strip(),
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
        "任务：根据以下剧本/歌词提炼角色、场景和道具设定卡，不生成分镜。\n\n"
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
            props = [{"name": str(p.get("name") or "").strip()[:80], "description": str(p.get("description") or "").strip()[:2000],
                      "image_prompt_en": str(p.get("image_prompt_en") or "").strip()[:2400]}
                     for p in (obj.get("props") or [])[:60] if isinstance(p, dict) and str(p.get("name") or "").strip()]
            if not characters and not scenes and not props:
                raise ValueError("模型没有识别出任何角色或场景")
            return {"characters": characters, "scenes": scenes, "props": props}
        except Exception as exc:  # ValueError / ValidationError
            last_error = str(exc).splitlines()[0][:300]
            if attempt < max_retries:
                user_prompt += "\n上次输出未通过校验，请只输出包含 characters、scenes、props 的合法 JSON 对象。"
                time.sleep(min(0.2, 0.05 * (2 ** attempt)))
                continue
            raise RuntimeError(f"LLM 角色/场景 JSON 校验失败（重试 {max_retries} 次后放弃）：{last_error}") from exc
    raise RuntimeError(last_error)
