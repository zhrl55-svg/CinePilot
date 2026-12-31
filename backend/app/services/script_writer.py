"""AI writer for story scripts and lyrics: generate from an idea or optimize existing text."""
from __future__ import annotations

import json
import re
from typing import Any

from app.adapters.llm import LLMError, get_effective_llm_settings, get_llm_provider

_TYPE_LABELS = {
    "lyrics": "歌词（适合拍摄 MV）",
    "script": "故事剧本（适合影视/短片分镜）",
    "advertisement": "广告短片脚本（有明确产品与情绪转折）",
    "custom": "创意文本",
}

_SYSTEM_LYRICS = (
    "你是一位专业作词人兼 MV 导演。根据用户的想法与意境要求，创作一首中文歌词（或英文歌词，若用户明确要求英文）。"
    "【要求】\n"
    "1. 结构完整，包含清晰的段落标记，如 [主歌1] [预副歌] [副歌] [间奏] [主歌2] [桥段] [尾副歌] [尾声]（按篇幅合理取舍）。\n"
    "2. 歌词要具象、有画面感，多用可拍摄的视觉意象（光影、景物、人物动作、天气、色彩），少喊空洞口号，方便后续转成 MV 分镜。\n"
    "3. 押韵自然、朗朗上口，情绪有递进与高潮。\n"
    "【输出格式】只返回一个合法 JSON 对象（不要 Markdown 代码块围栏），字段：\n"
    '{"title": "作品标题", "text": "完整歌词正文（段落之间用换行分隔）", "summary": "一句话说明主题与情绪弧线"}'
)

_SYSTEM_SCRIPT = (
    "你是一位资深编剧与电影导演。根据用户的想法构思，创作一个视觉化、可直接用于 AI 分镜的中文故事剧本。\n"
    "【要求】\n"
    "1. 按场次组织（例如「第一场 深夜咖啡馆 内景」「第2场 雨夜街头 外景」或直接写「内景·地点·时间」「外景·地点·时间」），方便分镜器切分场景。\n"
    "2. 写出具体场景动作、环境细节与角色对话（格式如：林晚：“你终于来了。”），对话简短有力、推动剧情，不要写大段心理旁白。\n"
    "3. 人物控制在 2~4 位主要角色，有明确的冲突、转折与收尾画面。\n"
    "【输出格式】只返回一个合法 JSON 对象（不要 Markdown 代码块围栏），字段：\n"
    '{"title": "作品标题", "text": "完整剧本正文（场次之间用空行分隔）", "summary": "一句话梗概与三幕结构说明"}'
)


def _extract_result(raw: str) -> dict[str, str]:
    txt = raw.strip()
    if "```" in txt:
        m = re.search(r"```(?:json)?\s*([\s\S]*?)```", txt)
        if m:
            txt = m.group(1).strip()
    try:
        obj = json.loads(txt)
        if isinstance(obj, dict) and str(obj.get("text") or "").strip():
            return {
                "title": str(obj.get("title") or "").strip()[:120],
                "text": str(obj["text"]).strip(),
                "summary": str(obj.get("summary") or "").strip()[:300],
            }
    except json.JSONDecodeError:
        pass
    # Fallback: treat non-empty response as plain text body if it has substance
    clean = txt.strip().strip('"')
    if len(clean) >= 20 and not clean.startswith("{"):
        return {"title": "", "text": clean, "summary": ""}
    raise ValueError("LLM 返回内容为空或不是有效的剧本 JSON")


def _offline_template(idea: str, content_type: str, optimize: bool) -> tuple[str, str, str]:
    core = (idea or "未命名主题").strip().splitlines()[0][:30] or "未命名主题"
    if content_type == "lyrics":
        body = (
            f"《{core}》\n\n"
            f"[主歌 1]\n清晨的第一缕光越过远山 / 落在你曾走过的河岸\n风把旧日记一页页翻开 / 每一行都写着「{core[:10]}」\n\n"
            "[副歌]\n向着辽阔的天地放声歌唱 / 让云和风带走所有迷惘\n岁月在脚下慢慢流淌 / 心之所向 就是故乡\n\n"
            "[尾奏]\n暮色温柔地合上天边 / 回声落在梦开始的地方\n"
        )
        return f"{core}（歌词初稿）", body, "离线基础结构模板：包含主歌与副歌骨架，建议补充具体意象和韵脚，或在上方配置大模型后重新生成。"

    body = (
        f"第一场 清晨的室内 内景\n"
        f"晨光透过窗帘缝隙落在桌面上。主角坐在桌前，看着手里的旧物件出神。\n"
        f"主角（轻声）：“{core[:16]}……到底意味着什么？”\n\n"
        f"第二场 户外街道/旷野 外景\n"
        f"主角推门走出，迎面吹来一阵风。远处天色渐亮，云层翻涌。\n"
        f"一个熟悉的身影站在前方，缓缓转过身来。\n"
        f"对方：“别站着了，该出发了。”\n\n"
        f"第三场 暮色山巅 外景\n"
        f"两人并肩站在高处，望着夕阳一点点染红天际，画面定格在背影上。\n"
    )
    return f"{core}（故事初稿）", body, "离线基础三幕场景框架：含分场与对话格式，可用来直接测试分镜；接入大模型后可写出更完整细腻的正文。"


def assist_script(
    *,
    mode: str,
    content_type: str,
    idea: str = "",
    existing_text: str = "",
    instruction: str = "",
) -> dict[str, Any]:
    if mode not in ("generate", "optimize"):
        return {"ok": False, "title": "", "text": "", "summary": "", "used_llm": False, "note": "mode 只能是 generate 或 optimize"}
    eff = get_effective_llm_settings()
    use_llm = eff.get("provider") == "openai_compatible" and bool(eff.get("base_url"))

    if not use_llm:
        # Offline deterministic scaffold (clearly labelled as non-LLM)
        base_idea = idea or existing_text[:80] or "故乡与远方"
        title, body, note = _offline_template(base_idea, content_type, mode == "optimize")
        if mode == "optimize" and existing_text.strip():
            # Provide existing text with a structural preface note so nothing is lost
            body = existing_text.strip()
            note = "当前未接入大模型（离线模式），已保留你的原文未改动。如需 AI 改写润色，请先在上方配置本地 Ollama（免费）或云端模型 API。"
        return {"ok": True, "title": title, "text": body, "summary": "", "used_llm": False, "note": note}

    sys_prompt = _SYSTEM_LYRICS if content_type == "lyrics" else _SYSTEM_SCRIPT
    type_label = _TYPE_LABELS.get(content_type, _TYPE_LABELS["custom"])

    if mode == "generate":
        if not idea.strip():
            return {"ok": False, "title": "", "text": "", "summary": "", "used_llm": False, "note": "请先输入你的想法或构思"}
        user_prompt = f"创作类型：{type_label}\n用户的想法与构思：\n{idea.strip()}\n\n请直接创作完整正文，按要求返回 JSON。"
    else:
        if not existing_text.strip():
            return {"ok": False, "title": "", "text": "", "summary": "", "used_llm": False, "note": "当前文本框为空，请先粘贴要优化的内容或先点击生成"}
        user_prompt = (
            f"创作类型：{type_label}\n"
            f"用户的原始构思背景：{idea.strip() or '未提供（请忠实于原文主题）'}\n"
            f"本次优化/改写要求：{instruction.strip() or '整体润色提升：更有画面感、情感更真挚、结构更紧凑、更适合后续 AI 分镜拍摄'}\n\n"
            f"待优化的现有文本：\n{existing_text.strip()}\n\n"
            "请输出完整改写后的版本（不要只写修改片段），按要求返回 JSON。"
        )

    timeout_s = max(90.0, float(eff.get("timeout_s") or 60))
    provider = get_llm_provider("openai_compatible")
    last_err = ""
    for attempt in range(2):
        try:
            prompt = user_prompt if attempt == 0 else user_prompt + "\n（上次输出格式不正确，请务必只输出一个包含 text 字段的合法 JSON 对象。）"
            raw = provider.complete(sys_prompt, prompt, timeout_s=timeout_s)
            res = _extract_result(raw)
            return {
                "ok": True, "title": res["title"], "text": res["text"], "summary": res["summary"],
                "used_llm": True, "note": f"已由大模型（{eff.get('model')}）{'优化完成' if mode == 'optimize' else '创作完成'}",
            }
        except (LLMError, ValueError) as exc:
            last_err = str(exc)[:300]
    return {"ok": False, "title": "", "text": "", "summary": "", "used_llm": True, "note": f"大模型生成失败：{last_err}（你的原文未被修改）"}
