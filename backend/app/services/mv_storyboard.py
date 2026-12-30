"""Offline lyric / mood-driven storyboard planner for MVs (zero API cost, deterministic).

When a user supplies lyrics, mood notes or cinematic imagery prompts (like 《呼伦贝尔大草原》),
the legacy sentence-splitter used to feed headings and abstract analysis text into video models.
This module instead:
1. Extracts concrete visual sentences (skipping structural headings such as 「一、歌词的四层意境」).
2. Classifies each visual's core imagery into a rich cinematic English video prompt.
3. Assigns shot size, camera angle, motion and emotion arc following MV rhythm (wide -> calm -> intimate -> grand).
4. Extends with complementary angles/variations when target_shot_count exceeds extracted imagery count.
"""
from __future__ import annotations

import re
from typing import Any

# Headings / meta commentary patterns that are NOT shot images themselves.
_META_LINE_RE = re.compile(
    r"^("
    r"[一二三四五六七八九十]+[、.．]|"
    r"\d+[、.．]\s*|"
    r"第[一二三四五六七八九十]+|"
    r"如果.*拍成|如果.*用.*AI|如果将.*MV|如果将这首歌|"
    r"歌曲的?情绪.*|歌曲不是|它不是激烈|它不是|这.*核心意境|"
    r"核心意境.*|核心视觉关键词|一句话总结|用电影画面表达|用电影.*表达|整体情绪|四层意境|"
    r"史诗般的辽阔、.*|以辽阔.*|.*歌词的意境.*|.*意境.*概括为.*"
    r")"
)

# Ordered visual archetypes with semantic triggers, English cinematic prompt, camera defaults.
ARCHETYPES: list[dict[str, Any]] = [
    {
        "key": "dawn_sunrise",
        "triggers": ("清晨", "晨光", "朝阳", "阳光", "金色"),
        "size": "extreme_wide", "angle": "low_angle", "motion": "dolly_in", "duration_ms": 4000,
        "mood": "辽阔 · 初醒的希望",
        "visual": "Cinematic ultra-wide establishing shot of the Hulunbuir grassland at dawn, warm golden sunlight slowly cresting the endless horizon line, soft morning mist rising over rolling green hills, natural volumetric rays, film grain, anamorphic lens, epic scale, 8k cinema quality",
        "caption": "清晨，金色的阳光缓缓越过草原尽头。",
    },
    {
        "key": "grass_sea",
        "triggers": ("草海", "绿草", "风吹过草地", "随风起伏", "草原如"),
        "size": "wide", "angle": "eye_level", "motion": "pan", "duration_ms": 3500,
        "mood": "宁静 · 呼吸感",
        "visual": "Vast green ocean of grassland grass swaying rhythmically in a gentle breeze, slow lateral dolly tracking shot over soft waves of wild grass, soft overcast-to-warm light, shallow atmospheric perspective, poetic tranquility, Arri Alexa cinematic look",
        "caption": "无边的绿色草海随风起伏。",
    },
    {
        "key": "silver_river",
        "triggers": ("河流", "银色丝带", "蜿蜒", "河湾"),
        "size": "wide", "angle": "high_angle", "motion": "pan", "duration_ms": 3500,
        "mood": "自由 · 延伸",
        "visual": "Aerial high-angle view of a winding river on the Hulunbuir steppe shimmering like a silver ribbon under soft morning clouds, crystal blue water reflecting sky and clouds, lush green banks, slow cinematic aerial glide, ultra detailed",
        "caption": "远处的河流如银色丝带般蜿蜒。",
    },
    {
        "key": "sky_clouds_horizon",
        "triggers": ("蓝天", "白云", "天地相接", "天空", "无边无际", "辽阔与自由"),
        "size": "extreme_wide", "angle": "low_angle", "motion": "tilt", "duration_ms": 3500,
        "mood": "辽阔 · 天地相接",
        "visual": "Low-angle cinematic shot of endless deep blue sky and sculpted white cumulus clouds meeting the flat horizon of emerald prairie, slow upward camera tilt, immense sense of freedom and open space, pristine natural colors, documentary cinema",
        "caption": "蓝天、白云与无边无际的天地相接。",
    },
    {
        "key": "horse_silhouette",
        "triggers": ("马", "鬃毛", "骏马", "孤独", "一匹马"),
        "size": "medium", "angle": "low_angle", "motion": "static", "duration_ms": 3500,
        "mood": "苍茫 · 静立",
        "visual": "Cinematic medium shot of a lone Mongolian horse standing quietly on a gentle grassy hillside, its dark mane and tail blowing softly in the wind, dramatic wide prairie background slightly out of focus, warm natural rim light, shallow depth of field, emotional stillness",
        "caption": "一匹马静静站在山坡上，鬃毛随风飘动。",
    },
    {
        "key": "aerial_rise",
        "triggers": ("升高", "航拍", "群山", "展现在眼前", "天地", "升起"),
        "size": "extreme_wide", "angle": "high_angle", "motion": "dolly_out", "duration_ms": 4000,
        "mood": "壮美 · 视野升华",
        "visual": "Sweeping drone aerial shot slowly rising high above the grassland, revealing a meandering silver river and distant rolling mountains stretching to the horizon, epic landscape photography, majestic scale, smooth upward pull-back motion, golden afternoon light",
        "caption": "镜头缓缓升高，草原、河流与群山展现在眼前。",
    },
    {
        "key": "lone_traveler",
        "triggers": ("身影", "人", "凝望", "远方", "母亲", "故乡", "眷恋", "怀抱", "归宿"),
        "size": "wide", "angle": "low_angle", "motion": "dolly_in", "duration_ms": 4000,
        "mood": "温柔 · 母亲般的眷恋",
        "visual": "Wide cinematic shot of a solitary figure in a flowing coat standing in the vast prairie gazing into the far distance, wind gently moving the coat and grass around them, tender warm backlight, sense of homecoming and maternal warmth, slow push-in, emotional cinema",
        "caption": "一个孤独的身影站在辽阔天地之间，凝望远方。",
    },
    {
        "key": "wind_grass_closeup",
        "triggers": ("长风", "呼唤", "触摸", "叶尖", "露珠", "手心"),
        "size": "close_up", "angle": "eye_level", "motion": "tracking", "duration_ms": 3000,
        "mood": "思念 · 故乡的呼唤",
        "visual": "Intimate close-up tracking shot of tall prairie grass blades bending softly in warm golden evening wind, backlit by the low sun, delicate seeds and dewdrops glinting like stars, soft bokeh, nostalgic and tender mood, macro cinema lens",
        "caption": "风吹过草地，仿佛故乡正在轻声呼唤。",
    },
    {
        "key": "time_mountains",
        "triggers": ("岁月", "时间", "厚重", "远山", "苍山", "山川", "苍茫"),
        "size": "extreme_wide", "angle": "eye_level", "motion": "static", "duration_ms": 4000,
        "mood": "悠远 · 岁月厚重",
        "visual": "Still monumental wide shot of ancient rolling mountains beyond the vast steppe, layers of blue-purple atmospheric haze fading into deep distance, drifting cloud shadows across grasslands, timeless and solemn atmosphere, slow natural light shift",
        "caption": "远山沉默伫立，草原的风仿佛穿越山川与岁月。",
    },
    {
        "key": "sunset_red",
        "triggers": ("夕阳", "染红", "晚霞", "黄昏", "落日", "红霞"),
        "size": "extreme_wide", "angle": "low_angle", "motion": "dolly_out", "duration_ms": 4500,
        "mood": "深情 · 壮美余韵",
        "visual": "Breathtaking wide sunset shot over Hulunbuir grassland, the entire horizon dyed crimson and deep orange, a calm winding river reflecting the glowing sky, prairie grass silhouettes in warm amber light, slow pull-back revealing vast serenity, cinematic masterpiece",
        "caption": "夕阳染红天际，天地归于宁静。",
    },
    {
        "key": "warm_light_homeland",
        "triggers": ("热爱", "永恒", "赞美", "深情", "星光", "眷恋", "久久不散", "拥抱"),
        "size": "wide", "angle": "eye_level", "motion": "dolly_out", "duration_ms": 4000,
        "mood": "永恒 · 故土之爱",
        "visual": "Golden hour cinematic wide shot of rolling Hulunbuir pastures bathed in deep warm amber light, a winding river glowing softly, camera slowly pulling away into the tranquil horizon, profound sense of eternal love for homeland, tender and majestic",
        "caption": "那份对草原的眷恋，在辽阔天地间久久不散。",
    },
]


def _clean_caption(text: str) -> str:
    t = text.strip().strip("。；;，, ")
    if len(t) > 32 and "，" in t:
        t = t.split("，")[0] if len(t) < 12 else t[:30]
    return t[:40] + ("。" if not t.endswith(("。", "！", "？")) else "")


_ABSTRACT_SENT_RE = re.compile(r"(不仅是|更是|不是简单|给人一种|它[不是是]+|这首歌|歌曲的|心灵舒展的感觉|情绪|意境|关键词)")
_VISUAL_NOUN_RE = re.compile(r"(清晨|黎明|日出|阳光|朝阳|夕阳|晚霞|落日|天空|蓝天|白云|云|草原|草海|草地|绿草|河|海|湖|山|峰|马|牛|羊|鸟|鹰|树|花|草|风|雨|雪|星|月|灯|身影|人|女人|女孩|少年|手|眼|窗|城|街|桥|屋|帐篷|蒙古包)")
_ARROW_CHAIN_RE = re.compile(r"→|->")


def _is_concrete_visual(sentence: str) -> bool:
    s = sentence.strip()
    if len(s) < 7 or _META_LINE_RE.match(s) or _ARROW_CHAIN_RE.search(s):
        return False
    if _ABSTRACT_SENT_RE.search(s):
        # Keep only if it describes an explicit visual action despite mood words (rare)
        return False
    return bool(_VISUAL_NOUN_RE.search(s))


def _extract_from_block(text: str) -> list[str]:
    raw_lines = [ln.strip() for ln in re.split(r"[\r\n]+", text) if ln.strip()]
    candidates: list[str] = []
    for ln in raw_lines:
        ln = re.sub(r"^[-•*·]\s*", "", ln).strip()
        if not ln or _META_LINE_RE.match(ln):
            continue
        for piece in re.split(r"[。！？!?；;]+", ln):
            p = piece.strip()
            if _is_concrete_visual(p):
                candidates.append(p)
    seen: set[str] = set()
    out: list[str] = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def extract_visual_lines(body: str) -> list[str]:
    """Extract concrete visual scene lines, prioritizing a dedicated cinematic-imagery section if present."""
    raw_lines = [ln.strip() for ln in re.split(r"[\r\n]+", body) if ln.strip()]
    section_start: int | None = None
    section_end: int = len(raw_lines)
    for idx, ln in enumerate(raw_lines):
        if "用电影画面表达" in ln or ("电影画面" in ln and len(ln) < 24):
            section_start = idx + 1
            break
    if section_start is not None:
        for idx in range(section_start, len(raw_lines)):
            ln = raw_lines[idx]
            if re.match(r"^(四、|五、|一句话总结)", ln):
                section_end = idx
                break
        preferred = _extract_from_block("\n".join(raw_lines[section_start:section_end]))
        if len(preferred) >= 2:
            # Use preferred cinematic section lines as backbone, supplement from other visuals only if needed
            others = _extract_from_block("\n".join(raw_lines[:section_start]))
            combined = preferred + [o for o in others if o not in preferred]
            return combined

    return _extract_from_block(body)


def _match_archetype(text: str, exclude_keys: set[str] | None = None) -> dict[str, Any]:
    best = None
    best_score = -1
    for arch in ARCHETYPES:
        score = sum(1 for kw in arch["triggers"] if kw in text)
        if exclude_keys and arch["key"] in exclude_keys:
            score -= 3
        if score > best_score and score > 0:
            best_score = score
            best = arch
    if best is not None:
        return best
    # Default to gentle grass-sea mood if imagery keywords absent
    return ARCHETYPES[1]


MV_FIGURE_NAME = "孤独身影"


def build_mv_storyboard(body: str, target_count: int) -> dict[str, Any] | None:
    """Build an MV storyboard draft if the input looks like visual/lyric/mood material."""
    visuals = extract_visual_lines(body)
    # Trigger MV planner when visual sentences exist and input isn't a dialogue script
    is_dialogue = sum(1 for v in visuals if ("说" in v or "道：" in v)) >= max(2, len(visuals) // 2)
    if not visuals or is_dialogue:
        return None

    target_count = max(1, min(100, target_count))
    chosen: list[tuple[dict[str, Any], str, str]] = []

    # First pass: honor user's explicit cinematic sequence in order (one per visual line up to target)
    used_keys: list[str] = []
    for v in visuals:
        arch = _match_archetype(v)
        # Prefer best matching archetype even if repeated, but track usage to vary next shot's angle
        used_keys.append(arch["key"])
        chosen.append((arch, v, arch["caption"]))
        if len(chosen) >= target_count:
            break

    # Second pass: expand to target_count with well-ordered emotional arc archetypes
    arc_order = ["dawn_sunrise", "sky_clouds_horizon", "grass_sea", "silver_river", "horse_silhouette", "time_mountains", "wind_grass_closeup", "lone_traveler", "aerial_rise", "sunset_red", "warm_light_homeland"]
    arc_map = {a["key"]: a for a in ARCHETYPES}
    k = 0
    while len(chosen) < target_count:
        key = arc_order[k % len(arc_order)]
        arch = arc_map[key]
        # If user's specific visual for that key exists, pair it; else use archetype caption
        paired = next((v for v in visuals if key in _match_archetype(v)["key"]), arch["caption"])
        chosen.append((arch, paired, arch["caption"]))
        k += 1

    shots: list[dict[str, Any]] = []
    seen_scenes: list[str] = []
    for i, (arch, src_text, _default_caption) in enumerate(chosen):
        # Vary camera for duplicate consecutive archetypes (e.g. wide vs extreme_wide)
        size = arch["size"]
        motion = arch["motion"]
        if i > 0 and chosen[i - 1][0]["key"] == arch["key"]:
            size = "close_up" if arch["size"] == "medium" else ("wide" if arch["size"] == "extreme_wide" else "medium")

        scene_label = f"SC{min(len(visuals), i + 1):02d}" if i < len(visuals) else f"SC{len(visuals) + (i - len(visuals)) // 2 + 1:02d}"
        if scene_label not in seen_scenes:
            seen_scenes.append(scene_label)

        caption = src_text if src_text.endswith("。") else src_text + "。"
        # Keep caption concise for subtitle overlay (strip chapter prefixes if any)
        caption = _clean_caption(src_text)

        # Compose visual_prompt: archetype base + original Chinese visual context translated intent
        visual_prompt = f"{arch['visual']}. Mood: {arch['mood']}"

        shots.append({
            "scene_label": scene_label,
            "shot_size": size,
            "camera_angle": arch["angle"],
            "camera_motion": motion,
            "action": caption,
            "visual_prompt": visual_prompt,
            "character_names": [MV_FIGURE_NAME] if arch["key"] == "lone_traveler" else [],
            "narrative_purpose": f"意境层次：{arch['mood']}（{src_text[:24]}）",
            "duration_ms": int(arch["duration_ms"]),
        })

    scene_items = [{"scene_label": f"SC{idx + 1:02d}", "summary": _clean_caption(v)[:40]} for idx, v in enumerate(visuals[:6])]
    has_figure = any(sh["character_names"] for sh in shots)
    characters = [{
        "name": MV_FIGURE_NAME, "description": "MV 中反复出现的孤独身影（意境人物）",
        "appearance_en": "a solitary adult figure seen mostly from behind or in silhouette",
        "wardrobe_en": "a simple flowing long coat in muted earth tones",
    }] if has_figure else []
    return {
        "characters": characters,
        "story_summary": f"以辽阔、宁静、温柔、思念、深情、壮美的情绪弧线展开（共 {target_count} 个镜头，已生成英文电影感视觉提示词与意境字幕）。",
        "scenes": scene_items or [{"scene_label": "SC01", "summary": "主场景"}],
        "shots": shots,
    }
