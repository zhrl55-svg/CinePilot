"""Offline narrative/script planner for dialogue and dramatic action scripts.

Complements mv_storyboard.py: handles dramatic prose, scene headings (场/内景/外景),
character dialogue lines (甲：「台词」 or 甲说：“…” ), and multi-beat action passages.
Teaches local deterministic planning basic cinematic grammar (establishing -> shot/reverse-shot -> reaction)
without any network calls or cost.
"""
from __future__ import annotations

import re
from typing import Any

# Dialogue patterns:
# 1) 「林晚：你终于来了。」 / 「陈默：“我们不能再等了。”」
# 2) 「林晚说：“……”」 / 「林晚低声问：……」
DLG_COLON_RE = re.compile(r"^([一-龥]{2,4})(?:低声|轻声|大声|冷冷地|平静地|激动地|哽咽地|忽然)?(?:说|道|问|答|喊|叫道|喊道|开口|开口说|接话)?[:：]\s*[\"“「『]?(.*?)[\"”」』]?\s*$")
DLG_QUOTE_RE = re.compile(r"^([一-龥]{2,4})(?:低声|轻声|大声|冷冷地|平静地|激动地|哽咽地|忽然)?(?:说|道|问|答|喊|叫道|喊道|开口).*?[\"“「『](.*?)[\"”」』]")

# Common narrative words that are NOT person names (avoid treating 清晨/窗外/这时 as characters)
_STOP_PREFIXES = {
    "清晨", "清晨的", "黄昏", "夜晚", "深夜", "凌晨", "窗外", "屋里", "门外", "这时", "此时", "突然", "忽然",
    "镜头", "画面", "故事", "场景", "一个", "男人", "女人", "老人", "男孩", "女孩", "众人", "大家", "所有人",
    "阳光", "月光", "灯光", "雨水", "风", "雨", "雪", "声音", "脚步", "脚步声", "电话", "手机", "远处", "近处",
    "内景", "外景", "第一场", "第二场", "字幕", "旁白", "画外音", "空气", "音乐", "城市", "草原", "房间",
}

ACTION_VERB_MAP: list[tuple[str, str]] = [
    ("推开门", "pushes open a wooden door with one hand, looking cautiously inside"),
    ("推门", "pushes open the door and steps forward"),
    ("走进", "walks into the space with steady, deliberate steps"),
    ("跑", "runs urgently forward, breath visible, fabric moving"),
    ("奔", "runs swiftly through the environment"),
    ("回头", "turns the head slowly to look back over the shoulder"),
    ("转身", "turns around decisively to face the opposite direction"),
    ("站起", "stands up slowly from the chair, chair sliding slightly"),
    ("坐下", "sits down slowly, posture heavy with thought"),
    ("抬头", "slowly lifts the head and raises eyes toward the light"),
    ("低头", "lowers the head, gaze dropping to the hands"),
    ("望向", "looks intently toward the distance, eyes fixed"),
    ("凝视", "stares intently, unblinking focus on the subject"),
    ("看", "looks toward the subject, gaze shifting subtly"),
    ("握", "tightens fingers around the object, knuckles slightly pale"),
    ("拿", "picks up the object carefully with both hands"),
    ("递", "extends an arm to hand over the item"),
    ("接", "reaches out and accepts the item with hesitation"),
    ("哭", "eyes glisten with tears, lower lip trembling"),
    ("流泪", "a tear rolls slowly down the cheek, catching the light"),
    ("擦", "raises a hand to wipe the face gently"),
    ("叹", "exhales a long slow sigh, shoulders sinking"),
    ("沉", "expression hardens, jaw tightening"),
    ("笑", "the corner of the mouth curves into a restrained smile"),
    ("沉默", "remains completely still and silent, tension in the eyes"),
    ("雨", "raindrops fall steadily, water dripping from surfaces"),
    ("风", "wind blows fabric and hair gently"),
    ("火", "warm flames flicker and dance, casting shifting light"),
    ("光", "light shifts softly across the walls and faces"),
]



PLACE_EN_MAP = [
    ("咖啡馆", "cozy coffee shop interior with warm lamps and wooden tables"),
    ("咖啡厅", "cozy coffee shop interior with warm lamps and wooden tables"),
    ("酒吧", "dimly lit bar counter with neon glow and glass reflections"),
    ("办公室", "modern office interior with desks and glass windows"),
    ("教室", "quiet classroom with rows of desks and chalkboard"),
    ("医院", "sterile hospital corridor with cool fluorescent lighting"),
    ("车站", "train station platform with departing train and steam"),
    ("机场", "spacious airport terminal with large glass windows"),
    ("街头", "urban city street with wet pavement and storefront lights"),
    ("街上", "urban city street with wet pavement and storefront lights"),
    ("雨夜", "rainy night street with reflections on wet asphalt"),
    ("天台", "rooftop terrace overlooking city skyline at dusk"),
    ("客厅", "lived-in living room with sofa and warm interior lighting"),
    ("卧室", "quiet bedroom with soft curtain-filtered light"),
    ("房间", "interior room with atmospheric practical lighting"),
    ("餐厅", "restaurant dining area with warm ambient light"),
    ("厨房", "home kitchen interior with warm stove light"),
    ("仓库", "industrial warehouse interior with shafts of dusty light"),
    ("森林", "dense forest with mist and sunbeams through trees"),
    ("海边", "open seashore with waves and horizon sky"),
    ("草原", "vast open grassland under expansive sky"),
    ("山顶", "mountain summit overlooking sea of clouds"),
    ("走廊", "narrow corridor with perspective leading lines"),
    ("电梯", "enclosed elevator interior with metallic walls"),
    ("停车场", "underground parking garage with concrete pillars"),
]


def _place_to_en(title: str) -> str:
    for kw, en in PLACE_EN_MAP:
        if kw in title:
            return en
    return "cinematic interior location, atmospheric background"


_ADVERB_SUFFIXES = ("低声", "轻声", "大声", "冷冷地", "平静地", "激动地", "哽咽地", "忽然", "缓缓")


def _extract_speaker_name(prefix: str) -> str | None:
    p = prefix.strip(" ，,的了着")
    for suf in _ADVERB_SUFFIXES:
        if p.endswith(suf):
            p = p[: -len(suf)]
    # If prefix still includes action words (e.g. 林晚追出门外), try 2-3 char name candidates
    candidates = [p]
    if len(p) > 3:
        candidates = [p[:2], p[:3]]
    for c in candidates:
        if not (2 <= len(c) <= 4) or c in _STOP_PREFIXES:
            continue
        if any(w in c for w in ("的", "在", "从", "向", "把", "被", "是", "有", "走", "跑", "推", "追", "看", "说", "道")):
            continue
        return c
    return None


DLG_PREFIX_COLON_RE = re.compile(r'^([一-龥]{2,10})(?:[^：:\n]{0,8})[:：]\s*["“「『](.+?)["”」』]?\s*$')


def _match_dialogue(line: str) -> tuple[str, str] | None:
    s = line.strip()
    s = re.sub(r"^[-•*]\s*", "", s)
    for pattern in (DLG_COLON_RE, DLG_PREFIX_COLON_RE):
        m = pattern.match(s)
        if m:
            name = _extract_speaker_name(m.group(1))
            txt = m.group(2).strip().strip("\"”」』")
            if name and txt:
                return name, txt
    m2 = DLG_QUOTE_RE.match(s)
    if m2:
        name = _extract_speaker_name(m2.group(1))
        if name and m2.group(2).strip():
            return name, m2.group(2).strip()
    return None


def _action_to_visual(text: str) -> tuple[str, list[str]]:
    """Translate common Chinese action keywords into concrete English visual phrases (deterministic local dictionary)."""
    phrases: list[str] = []
    used_chars: list[str] = []
    for kw, en in ACTION_VERB_MAP:
        if kw in text:
            phrases.append(en)
            break
    # Look for known character names embedded before verbs (2-3 char Chinese words not in stop set)
    for m in re.finditer(r"([一-龥]{2,3})(?=(推|走|跑|奔|回|转|站|坐|抬|低|望|凝|看|握|拿|递|接|哭|流|擦|叹|沉|笑))", text):
        nm = _extract_speaker_name(m.group(1))
        if nm and nm not in used_chars:
            used_chars.append(nm)
    if not phrases:
        phrases.append("subtle natural body movement and expressive eye motion within the scene, cinematic realism")
    return "; ".join(phrases[:2]), used_chars


def build_script_storyboard(body: str, target_count: int, aspect_ratio: str = "16:9") -> dict[str, Any] | None:
    """Build storyboard for dramatic scripts with dialogue or multi-character actions. Returns None if better handled by generic planner."""
    raw_lines = [ln.strip() for ln in re.split(r"[\r\n]+", body) if ln.strip()]

    # Expand punctuation-merged single-paragraph prose: keep dialogue intact per speaker turn
    expanded: list[str] = []
    for ln in raw_lines:
        # Split after closing quotes followed by more text
        parts = re.split(r"(?<=[”」』])(?=\S)|(?<=[。！？!?])(?![”」』])(?=\S)", ln)
        for p in parts:
            if p.strip():
                expanded.append(p.strip())

    dialogue_turns: list[tuple[str, str]] = []
    speakers: list[str] = []
    scene_blocks: list[dict[str, Any]] = []

    current_scene = {"label": "SC01", "title": "主场景", "lines": []}
    scene_blocks.append(current_scene)

    for ln in expanded:
        # Scene headings: 【第一场】 内景·咖啡馆·夜 / 第一场：雨夜街头
        is_short_place = (
            len(ln) <= 14
            and not re.search(r"[。！？!?，,；;]", ln)
            and not _match_dialogue(ln)
            and any(k in ln for k in ("馆", "店", "室", "房", "厅", "街", "路", "站", "场", "台", "顶", "边", "林", "原", "山", "廊", "梯", "库", "内", "外", "夜", "晨", "午", "晚"))
        )
        if re.match(r"^(第[一二三四五六七八九十0-9]+[场幕]|[【\[]SC\d+|内景|外景)", ln) or is_short_place:
            clean_h = re.sub(r"^[【\[（(]?第[一二三四五六七八九十0-9]+[场幕][】\]]?", "", ln).strip()
            clean_h = re.sub(r"^(内景|外景)\s*[·:：\-—]?\s*", "", clean_h)
            clean_h = re.sub(r"\s*[·:：\-—]\s*(夜|日|清晨|黄昏|傍晚|黎明|深夜|白天|晚上)$", "", clean_h)
            clean_h = clean_h.strip(" ·:：-—")[:30] or f"场景{len(scene_blocks) + 1}"
            label_name = clean_h
            current_scene = {"label": f"SC{len(scene_blocks) + 1:02d}", "title": label_name, "lines": []}
            scene_blocks.append(current_scene)
            continue
        dlg = _match_dialogue(ln)
        if dlg:
            speaker, text = dlg
            if speaker not in speakers:
                speakers.append(speaker)
            current_scene["lines"].append(("dialogue", speaker, text))
            dialogue_turns.append((speaker, text))
        else:
            # Strip pure narrative stage directions in parentheses if huge
            clean_ln = re.sub(r"^[（(].*?[)）]\s*", "", ln).strip()
            if len(clean_ln) >= 3 and not clean_ln.startswith(("任务", "目标镜头数", "原始剧本")):
                current_scene["lines"].append(("action", "", clean_ln))

    non_empty_scenes = [s for s in scene_blocks if s["lines"]]
    if not non_empty_scenes:
        return None

    # If there is NO dialogue and only one generic sentence without characters, let general planner handle it
    total_units = sum(len(s["lines"]) for s in non_empty_scenes)
    if not dialogue_turns and total_units <= 1:
        return None


    shots: list[dict[str, Any]] = []
    # Build shots per scene respecting dramatic grammar
    for scene in non_empty_scenes:
        sc_label = scene["label"]
        title = scene["title"]
        lines = scene["lines"]

        # 1. Establishing master shot for each scene (skip only if target extremely tiny)
        first_action_text = next((t for kind, _, t in lines if kind == "action"), lines[0][2] if lines[0][0] == "action" else f"{title}环境全貌")
        first_vis_en, _ = _action_to_visual(first_action_text)

        # Dialogue scene detection: 2+ speakers in this scene
        dlg_speakers_here = []
        for kind, sp, _ in lines:
            if kind == "dialogue" and sp not in dlg_speakers_here:
                dlg_speakers_here.append(sp)

        # Distribute target shot budget across scenes proportionally
        budget = max(len(lines) + 1, target_count // max(1, len(non_empty_scenes)) + 1)
        scene_shots: list[dict[str, Any]] = []

        # Opening establishing shot
        chars_here = dlg_speakers_here if dlg_speakers_here else []
        role_alias: dict[str, str] = {}
        for idx_c, sp_name in enumerate(dlg_speakers_here):
            role_alias[sp_name] = "the lead character" if idx_c == 0 else ("the second character" if idx_c == 1 else f"supporting character {idx_c}")
        chars_txt = (", ".join(role_alias[c] for c in chars_here) + " present in the frame. ") if chars_here else ""
        scene_shots.append({
            "scene_label": sc_label,
            "shot_size": "wide", "camera_angle": "eye_level", "camera_motion": "dolly_in",
            "action": f"{title}——{first_action_text[:32]}",
            "visual_prompt": f"Cinematic master establishing wide shot, {_place_to_en(title)}, {chars_txt}{first_vis_en}, soft volumetric lighting, realistic texture, 35mm lens, shallow atmospheric depth",
            "narrative_purpose": f"定场交代空间与人物关系（{title}）",
            "duration_ms": 3500,
            "character_names": chars_here,
        })

        last_speaker = None
        for kind, sp, text in lines:
            if kind == "dialogue":
                is_first_of_pair = sp != last_speaker
                # Alternate sizes between medium close-up (over-shoulder / medium) and close-up on emphasis
                size = "medium" if is_first_of_pair else "close_up"
                angle = "eye_level" if is_first_of_pair else "low_angle"
                # Visual prompt describes the SPEAKING ACTION, never pastes Chinese dialogue words into the video prompt
                who_en = role_alias.get(sp, "the character")
                vis = (
                    f"Cinematic {('medium close-up over-the-shoulder' if size == 'medium' else 'tight close-up reaction')} shot of {who_en}, "
                    f"natural lip-sync mouth movement while speaking, expressive subtle eye and brow emotion, "
                    f"shallow depth of field with blurred {_place_to_en(title)} in the background, warm practical light on face, cinematic 50mm lens"
                )
                scene_shots.append({
                    "scene_label": sc_label,
                    "shot_size": size, "camera_angle": angle, "camera_motion": "static",
                    "action": f"{sp}：{text[:34]}{'…' if len(text) > 34 else ''}",
                    "visual_prompt": vis,
                    "narrative_purpose": f"角色对话正反打：{sp}表达立场（台词：{text[:30]}）",
                    "duration_ms": 3200 if len(text) < 18 else 4500,
                    "character_names": [sp],
                })
                last_speaker = sp
            else:
                vis_action, found_chars = _action_to_visual(text)
                # Assign medium or close-up depending on detail words
                detail_hint = any(k in text for k in ("手", "眼", "泪", "信", "刀", "表", "照片", "脸"))
                size = "close_up" if detail_hint else ("medium" if found_chars else "wide")
                chars_for_shot = list(dict.fromkeys(found_chars + (dlg_speakers_here[:1] if not found_chars and dlg_speakers_here else [])))
                char_part = f"Featuring {', '.join(role_alias.get(c, 'a character') for c in chars_for_shot)}. " if chars_for_shot else ""
                scene_shots.append({
                    "scene_label": sc_label,
                    "shot_size": size, "camera_angle": "eye_level", "camera_motion": "tracking" if ("走" in text or "跑" in text) else "dolly_in",
                    "action": text[:40] + ("…" if len(text) > 40 else ""),
                    "visual_prompt": f"Cinematic {size} shot, {char_part}{vis_action}, set in {_place_to_en(title)}, natural lighting with realistic shadows, 50mm cinematic lens, fine film grain",
                    "narrative_purpose": f"动作与细节推进：{text[:24]}",
                    "duration_ms": 3000 if detail_hint else 3500,
                    "character_names": chars_for_shot,
                })

        # Closing reaction / wide beat if dialogue scene had back-and-forth and budget allows
        if len(dlg_speakers_here) >= 2 and len(scene_shots) >= 3:
            scene_shots.append({
                "scene_label": sc_label,
                "shot_size": "medium", "camera_angle": "eye_level", "camera_motion": "dolly_out",
                "action": f"{title}：两人陷入短暂的沉默与对视",
                "visual_prompt": f"Cinematic two-shot medium frame of {role_alias.get(dlg_speakers_here[0], 'the lead character')} and {role_alias.get(dlg_speakers_here[1], 'the second character')} facing each other in {_place_to_en(title)}, heavy silence and emotional tension in body language, gentle slow pull-back camera, atmospheric lighting",
                "narrative_purpose": "收束本场情绪：留白、对视与潜台词余韵",
                "duration_ms": 3500,
                "character_names": dlg_speakers_here[:2],
            })

        shots.extend(scene_shots[:max(3, budget)])

    # Fit target_count by trimming middle non-critical or repeating evenly if target larger
    target_count = max(1, min(100, target_count))
    if len(shots) > target_count:
        # Always preserve each scene's first establishing shot
        keep_indices = [i for i, s in enumerate(shots) if s["narrative_purpose"].startswith("定场")]
        rest = [i for i in range(len(shots)) if i not in keep_indices]
        slots = max(0, target_count - len(keep_indices))
        if slots < len(rest):
            step = len(rest) / max(slots, 1)
            picked_rest = [rest[int(i * step)] for i in range(slots)]
            final_idx = sorted(keep_indices + picked_rest)[:target_count]
        else:
            final_idx = list(range(target_count))
        shots = [shots[i] for i in final_idx]
    elif len(shots) < target_count and shots:
        extra_pool = [s for s in shots if not s["narrative_purpose"].startswith("定场")] or shots
        k = 0
        while len(shots) < target_count:
            base = extra_pool[k % len(extra_pool)]
            cp = dict(base)
            # Vary angle for inserted inserts
            if cp["shot_size"] == "medium":
                cp["shot_size"] = "close_up"
            else:
                cp["shot_size"] = "medium"
            cp["action"] = f"细节特写补充：{base['action'][:28]}"
            cp["visual_prompt"] = base["visual_prompt"] + ", closer framing emphasizing micro-expression"
            same_scene_idx = [idx for idx, s_item in enumerate(shots) if s_item["scene_label"] == base["scene_label"]]
            insert_pos = (max(same_scene_idx) + 1) if same_scene_idx else len(shots)
            shots.insert(insert_pos, cp)
            k += 1

    # Re-number order timeline hints
    shots = shots[:target_count]
    summary = f"识别到 {len(non_empty_scenes)} 个场景、{len(speakers)} 位角色（{('、'.join(speakers)) if speakers else '群像动作'}），采用定场全景 + 正反打/动作拆解分镜结构（共 {len(shots)} 镜）。"
    scenes_out = [{
        "scene_label": s["label"], "name": s["title"], "summary": s["title"],
        "environment_en": _place_to_en(s["title"]), "lighting_en": "",
    } for s in non_empty_scenes]
    used_names = {n for sh in shots for n in sh.get("character_names") or []}
    characters_out = [{"name": sp, "description": "", "appearance_en": "", "wardrobe_en": ""} for sp in speakers if sp in used_names]

    return {
        "story_summary": summary,
        "characters": characters_out,
        "scenes": scenes_out,
        "shots": shots,
    }
