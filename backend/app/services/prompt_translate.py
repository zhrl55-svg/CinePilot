"""Chinese <-> English video prompt translation (LLM-first with deterministic local fallback)."""
from __future__ import annotations

import json
import re

from app.adapters.llm import LLMError, get_effective_llm_settings, get_llm_provider


def _complete_text(provider, system_prompt: str, user_prompt: str, *, timeout_s: float | None = None) -> str:
    """Prefer plain-text completion (no JSON response_format) so translations are not wrapped in JSON."""
    fn = getattr(provider, "complete_text", None)
    if callable(fn):
        return fn(system_prompt, user_prompt, timeout_s=timeout_s)
    return provider.complete(system_prompt, user_prompt, timeout_s=timeout_s)


def _unwrap_translation_text(raw: str) -> str:
    """Strip code fences / quotes and unwrap JSON-wrapped replies such as {"content": "..."}."""
    out = (raw or "").strip()
    out = re.sub(r"^```(?:json|text)?\s*", "", out, flags=re.I)
    out = re.sub(r"\s*```$", "", out).strip()
    if out.startswith("{") and out.endswith("}"):
        try:
            obj = json.loads(out)
        except Exception:
            obj = None
        if isinstance(obj, dict):
            for key in ("content", "translation", "text", "result", "chinese", "english", "output", "prompt"):
                val = obj.get(key)
                if isinstance(val, str) and val.strip():
                    out = val.strip()
                    break
            else:
                strings = [v for v in obj.values() if isinstance(v, str) and v.strip()]
                if len(strings) == 1:
                    out = strings[0].strip()
    out = out.strip().strip("`").strip()
    out = re.sub(r"^(?:prompt|translation|english|chinese|英文|中文|译文|翻译)\s*[:：]\s*", "", out, flags=re.I).strip()
    return out.strip('"').strip()

TRANSLATE_SYSTEM = (
    "你是电影文生视频提示词导演与翻译师。把用户给出的中文画面/镜头提示词改写成生动、具体的英文文生视频视觉提示。"
    "要求：1) 只输出英文提示词本身，严禁包含任何中文字符、解释、引号或 Markdown；"
    "2) 保留原文中的主体、服装、场景、光线、颜色与景别信息；"
    "3) 强化动作与微表情：具体描写身体部位（手、臂、肩、头、重心）的连续动作轨迹与发力细节，以及眼神方向、眉毛、眼睑、嘴角与面部肌肉的微表情变化，不要只写 stand/look 这类笼统词；"
    "4) 明确机位角度与运镜方式（如 low-angle shot / over-the-shoulder view，以及 slow push-in / smooth tracking shot / gentle arc orbit / handheld breathing / pan / pull-back 等具体镜头运动），若原文未指定则挑一种与情绪匹配的具体运镜写出；"
    "5) 严禁写入对话台词文字或字幕文字；6) 控制在 60~120 个英文单词；7) 直接输出纯文本英文提示词，不要输出 JSON、键值结构或任何包装格式。"
)

_WORDS: list[tuple[str, str]] = [
    ("清晨", "early morning"), ("日出", "sunrise"), ("黎明", "dawn"), ("黄昏", "dusk"), ("夕阳", "setting sun"),
    ("傍晚", "evening"), ("深夜", "late night"), ("夜晚", "at night"), ("白天", "daytime"), ("金色阳光", "golden sunlight"),
    ("阳光", "sunlight"), ("月光", "moonlight"), ("逆光", "backlight"), ("轮廓光", "rim light"), ("暖色", "warm tones"),
    ("冷色", "cool tones"), ("柔和", "soft"), ("自然光", "natural lighting"), ("灯光", "practical lighting"),
    ("大远景", "extreme wide shot"), ("远景", "wide shot"), ("全景", "wide shot"), ("中景", "medium shot"),
    ("近景", "close-up shot"), ("特写", "close-up"), ("航拍", "aerial drone view"), ("俯视", "high angle"), ("仰视", "low angle"),
    ("平视", "eye-level angle"), ("推进", "slow push-in camera"), ("推镜", "dolly in"), ("拉远", "camera pulling back"),
    ("横摇", "panning camera"), ("跟拍", "tracking shot"), ("固定", "static locked-off camera"),
    ("草原", "vast grassland"), ("草海", "sea of grass"), ("草地", "meadow"), ("河流", "winding river"),
    ("山脉", "mountain ranges"), ("群山", "distant mountains"), ("山坡", "hillside"), ("天空", "open sky"),
    ("白云", "white clouds"), ("蓝天", "blue sky"), ("大海", "open sea"), ("湖边", "lakeside"), ("湖", "lake"),
    ("雨夜", "rainy night"), ("雨", "rain"), ("雪", "snow"), ("雾", "mist"), ("霓虹", "neon lights"),
    ("咖啡馆", "cozy coffee shop"), ("街道", "city street"), ("街", "street"), ("房间", "room"), ("室内", "interior"),
    ("窗", "window"), ("马", "horse"), ("骏马", "stallion"), ("鬃毛", "flowing mane"), ("女孩", "young woman"),
    ("女孩", "young woman"), ("女人", "woman"), ("男人", "man"), ("少年", "young man"), ("老人", "elderly person"),
    ("身影", "solitary figure"), ("旅人", "lone traveler"), ("背影", "back view"), ("剪影", "silhouette"),
    ("黑色", "black"), ("白色", "white"), ("红色", "crimson"), ("蓝色", "blue"), ("绿色", "lush green"), ("金色", "golden"),
    ("银色", "silver"), ("长发", "long hair"), ("短发", "short hair"), ("眼镜", "wearing glasses"),
    ("风衣", "trench coat"), ("外套", "coat"), ("裙子", "dress"), ("裙子", "dress"), ("衬衫", "shirt"),
    ("站", "standing"), ("走", "walking"), ("跑", "running"), ("奔跑", "running fast"), ("坐", "sitting"),
    ("回头", "looking back over the shoulder"), ("转身", "turning around"), ("抬头", "raising head"),
    ("低头", "lowering head"), ("望向", "gazing toward"), ("凝望", "gazing into the distance"), ("微笑", "smiling gently"),
    ("风吹", "wind blowing"), ("随风", "swaying in the wind"), ("飘动", "drifting gently in the wind"),
    ("起伏", "rolling in gentle waves"), ("缓缓", "slowly"), ("静静", "quietly and still"), ("电影感", "cinematic look"),
]


def translate_offline(text: str) -> str:
    """Deterministic local glossary-based translation used when no LLM is configured."""
    matched: list[str] = []
    for zh, en in _WORDS:
        if zh in text and en not in matched:
            matched.append(en)
    if matched:
        # Compose a natural cinematic English prompt from matched visual phrases
        body = ", ".join(matched[:14])
        return f"Cinematic film still, {body}, natural lighting, shallow depth of field, photorealistic detail, film grain."
    return "Cinematic film shot, dynamic composition, photorealistic detail, natural lighting, shallow depth of field, film grain."


def translate_to_english(text: str) -> dict:
    clean = (text or "").strip()
    if not clean:
        return {"english": "", "used_llm": False, "note": "中文提示词为空"}
    eff = get_effective_llm_settings()
    if eff.get("provider") == "openai_compatible" and eff.get("base_url"):
        try:
            provider = get_llm_provider("openai_compatible")
            raw = _complete_text(provider, TRANSLATE_SYSTEM, clean, timeout_s=min(90.0, float(eff.get("timeout_s") or 60)))
            out = _unwrap_translation_text(raw)
            # Reject if model echoed mostly Chinese
            cn_chars = sum(1 for c in out if "一" <= c <= "龥")
            if out and cn_chars < 10:
                return {"english": out, "used_llm": True, "note": f"已由大模型（{eff.get('model')}）翻译成英文"}
        except (LLMError, Exception) as exc:  # noqa: BLE001
            note = str(exc)[:160]
            return {"english": translate_offline(clean), "used_llm": False, "note": f"大模型翻译未成功（{note}），已用本地词组映射生成英文，可在界面编辑微调"}
    return {"english": translate_offline(clean), "used_llm": False, "note": "当前未启用外部大模型，已用本地词组映射生成英文（接入大模型后翻译更自然准确）"}


TRANSLATE_IMAGE_TO_EN_SYSTEM = (
    "你是专业的中英视觉提示词翻译师。将用户给出的中文文生图视觉提示词忠实翻译成英文。"
    "保留原文全部主体、外观、服装、物件、空间关系、构图、色彩、材质、光线和风格信息；不得新增、删减或改写画面事实。"
    "不要添加视频动作、运镜、景别、镜头运动、景深或原文没有的审美修饰。只输出英文译文，不要解释、标题、引号或 Markdown。"
)

TRANSLATE_IMAGE_TO_CN_SYSTEM = (
    "你是专业的中英视觉提示词翻译师。将用户给出的英文文生图视觉提示词准确翻译成中文。"
    "逐项保留主体、外观、服装、物件、空间关系、构图、色彩、材质、光线和风格，不得新增或删减画面事实。"
    "只输出中文译文，不要解释、标题、引号或 Markdown。"
)


def _translate_with_google_web(text: str, direction: str) -> str | None:
    """Use Google's public web translation endpoint without an API key."""
    try:
        import httpx

        source, target = ("zh-CN", "en") if direction == "cn2en" else ("en", "zh-CN")
        response = httpx.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": source, "tl": target, "dt": "t", "q": text},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=12.0,
        )
        response.raise_for_status()
        payload = response.json()
        segments = payload[0] if isinstance(payload, list) and payload else []
        translated = "".join(str(segment[0]) for segment in segments if isinstance(segment, list) and segment and segment[0]).strip()
        return translated or None
    except Exception:  # noqa: BLE001
        return None


def translate_image_prompt_to_english(text: str) -> dict:
    clean = (text or "").strip()
    if not clean:
        return {"english": "", "used_llm": False, "note": "中文提示词为空"}
    google = _translate_with_google_web(clean, "cn2en")
    if google:
        return {"english": google, "used_llm": False, "used_google": True, "translator": "Google 翻译", "note": "已由 Google 翻译"}
    eff = get_effective_llm_settings()
    if eff.get("provider") == "openai_compatible" and eff.get("base_url"):
        try:
            provider = get_llm_provider("openai_compatible")
            raw = _complete_text(provider, TRANSLATE_IMAGE_TO_EN_SYSTEM, clean, timeout_s=min(90.0, float(eff.get("timeout_s") or 60)))
            out = _unwrap_translation_text(raw)
            cn_chars = sum(1 for c in out if "一" <= c <= "龥")
            if out and cn_chars < 10:
                return {"english": out, "used_llm": True, "used_google": False, "translator": "大模型", "note": f"已由大模型（{eff.get('model')}）忠实翻译成英文"}
        except Exception as exc:  # noqa: BLE001
            return {"english": translate_offline(clean), "used_llm": False, "note": f"大模型翻译未成功（{str(exc)[:120]}）"}
    return {"english": translate_offline(clean), "used_llm": False, "note": "未启用大模型，使用本地词组映射"}


def translate_image_prompt_to_chinese(text: str) -> dict:
    clean = (text or "").strip()
    if not clean:
        return {"chinese": "", "used_llm": False}
    cn_count = sum(1 for c in clean if "一" <= c <= "龥")
    if cn_count > len(clean) * 0.4:
        return {"chinese": clean, "used_llm": False}
    google = _translate_with_google_web(clean, "en2cn")
    if google:
        return {"chinese": google, "used_llm": False, "used_google": True, "translator": "Google 翻译", "note": "已由 Google 翻译"}
    eff = get_effective_llm_settings()
    if eff.get("provider") == "openai_compatible" and eff.get("base_url"):
        try:
            provider = get_llm_provider("openai_compatible")
            raw = _complete_text(provider, TRANSLATE_IMAGE_TO_CN_SYSTEM, clean, timeout_s=min(90.0, float(eff.get("timeout_s") or 60)))
            out = _unwrap_translation_text(raw)
            if out:
                return {"chinese": out, "used_llm": True, "used_google": False, "translator": "大模型"}
        except Exception:  # noqa: BLE001
            pass
    return {"chinese": f"【中文译文待补充】{clean[:80]}", "used_llm": False}


TRANSLATE_TO_CN_SYSTEM = (
    "你是电影镜头提示词翻译师。把用户给出的英文视频生成提示词准确、通顺地翻译成中文。"
    "要求：1) 只输出中文译文本身，不要任何解释、标题或 Markdown；"
    "2) 如果原文是带 subject_definitions / summary / detailed_description / overall_soundscape 等分段结构的英文，"
    "请按原文的段落结构逐段翻译（保留 subject_definitions:、summary:、detailed_description: 等英文字段名，以及 <Subject N>、<Picture N>、<Scene N>、[Shot N] 等英文标签原样不翻译，正文用中文）；"
    "3) 忠实保留主体外貌服装、环境、光线、动作、镜头景别与运镜等细节，不要自己增删画面内容；"
    "4) 直接输出纯文本中文译文，不要输出 JSON、键值结构或任何包装格式。"
)


def translate_to_chinese(text: str) -> dict:
    clean = (text or "").strip()
    if not clean:
        return {"chinese": "", "used_llm": False}
    # Fast path: already Chinese
    cn_count = sum(1 for c in clean if "一" <= c <= "龥")
    if cn_count > len(clean) * 0.4:
        return {"chinese": clean, "used_llm": False}
    eff = get_effective_llm_settings()
    if eff.get("provider") == "openai_compatible" and eff.get("base_url"):
        try:
            provider = get_llm_provider("openai_compatible")
            raw = _complete_text(provider, TRANSLATE_TO_CN_SYSTEM, clean, timeout_s=min(90.0, float(eff.get("timeout_s") or 60)))
            out = _unwrap_translation_text(raw)
            if out:
                return {"chinese": out, "used_llm": True}
        except Exception:  # noqa: BLE001
            pass
    return {"chinese": f"【镜头画面中文描述】{(text or '')[:80]}", "used_llm": False}
