"""Version-specific prompt adapters for verified real model versions (T403 / T406).

Implements the ModelAdapter contract from docs/ARCHITECTURE.md:
    compile(shot: dict, capabilities: dict) -> dict
    validate(shot: dict, capabilities: dict) -> list[dict]

Rules:
- Only reads parameters present in `capabilities` (sourced from ModelVersion rows backed by evidence rows).
- Never invents values for keys that are None / missing.
- Adapters never touch the database and never modify the original Shot row.
"""
from __future__ import annotations

import re
from typing import Any, Protocol

_CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_CAMERA_WORDS = ("shot", "camera", "dolly", "pan ", "panning", "tracking", "close-up", "close up", "wide", "aerial", "lens", "tilt")
NO_ENGLISH_WARNING = (
    "[PROMPT_NOT_ENGLISH] 该镜头没有英文视觉提示（导演备注为空或为中文），已回退使用中文动作描述；"
    "建议用 AI 分镜重新生成，或在分镜编辑器「导演备注」里填写英文画面描述"
)


def is_english(text: str) -> bool:
    return bool(text and text.strip()) and not _CJK_RE.search(text)


def _motion_phrase(shot: dict) -> str:
    return {
        "static": "locked-off static camera", "pan": "smooth horizontal pan", "tilt": "slow vertical tilt",
        "dolly_in": "slow dolly-in push", "dolly_out": "smooth dolly-out pull back",
        "tracking": "tracking shot following the subject", "handheld": "subtle handheld camera movement",
        "custom": "purposeful camera movement",
    }.get(shot.get("camera_motion", "static"), "steady camera")


def _core_visual(shot: dict) -> tuple[str, bool]:
    """English visual description for the shot and whether it is genuinely English.

    Prefers the planner's English visual prompt, then a vision description of the shot's reference /
    first-frame / last-frame image, and only then falls back to the raw (possibly Chinese) action.
    """
    visual = (shot.get("visual_en") or "").strip().rstrip(".")
    if visual:
        return visual, True
    vision_visual = (shot.get("vision_visual_en") or "").strip().rstrip(".")
    if vision_visual:
        return vision_visual, True
    return f"Action: {(shot.get('action') or '').strip()}", False


def _clip_words(text: str, max_words: int) -> str:
    t = re.sub(r"\s+", " ", (text or "")).strip().rstrip(".")
    words = t.split()
    if len(words) <= max_words:
        return t
    return " ".join(words[:max_words]).rstrip(",;") + "..."


def _ensure_period(text: str) -> str:
    t = (text or "").strip()
    if not t:
        return ""
    return t if t[-1] in ".!?" else t + "."


def _vision_sentences(shot: dict, *, include_references: bool = True) -> list[str]:
    """English sentences describing what the shot's analyzed reference / keyframe images show."""
    entries = [
        r for r in (shot.get("reference_vision") or [])
        if isinstance(r, dict) and (r.get("description_en") or r.get("summary"))
    ]
    out: list[str] = []
    ff = next((e for e in entries if e.get("role") == "first_frame"), None)
    lf = next((e for e in entries if e.get("role") == "last_frame"), None)
    if ff is not None:
        out.append(_ensure_period("The first frame shows " + _clip_words(ff.get("description_en") or ff.get("summary") or "", 55)))
    if lf is not None:
        out.append(_ensure_period("The last frame shows " + _clip_words(lf.get("description_en") or lf.get("summary") or "", 55)))
    if include_references:
        for i, e in enumerate([x for x in entries if x.get("role") == "reference"], 1):
            out.append(_ensure_period(f"Reference image {i} shows " + _clip_words(e.get("description_en") or e.get("summary") or "", 55)))
    return out


def _media_role_sentences(shot: dict) -> list[str]:
    """Natural-language role of every media input (Gemini Omni guidance: describe inputs in plain language, no tags)."""
    entries = [r for r in (shot.get("reference_vision") or []) if isinstance(r, dict)]
    roles = list(shot.get("reference_roles") or [])
    out: list[str] = []
    ff = next((e for e in entries if e.get("role") == "first_frame"), None)
    lf = next((e for e in entries if e.get("role") == "last_frame"), None)
    has_ff = ff is not None or "first_frame" in roles
    has_lf = lf is not None or "last_frame" in roles
    if has_ff:
        desc = _clip_words((ff or {}).get("description_en") or (ff or {}).get("summary") or "", 55)
        out.append(_ensure_period(
            "Use the provided first-frame image as the exact opening frame of the video"
            + (f", which shows {desc}" if desc else "")
        ))
    if has_lf:
        desc = _clip_words((lf or {}).get("description_en") or (lf or {}).get("summary") or "", 55)
        out.append(_ensure_period(
            "Use the provided last-frame image as the exact final frame that the video ends on"
            + (f", which shows {desc}" if desc else "")
        ))
    ref_entries = [e for e in entries if e.get("role") == "reference"]
    n_refs = len(ref_entries) or sum(1 for r in roles if r == "reference")
    for i in range(1, n_refs + 1):
        e = ref_entries[i - 1] if i - 1 < len(ref_entries) else {}
        desc = _clip_words(e.get("description_en") or e.get("summary") or "", 55)
        out.append(_ensure_period(
            f"Use reference image {i} as the visual reference for the subject's appearance, styling, environment and visual style"
            + (f"; it shows {desc}" if desc else "")
        ))
    return out


def _needs_camera_vocab(visual: str, has_english: bool) -> bool:
    low = visual.lower()
    return not has_english or not any(w in low for w in _CAMERA_WORDS)


def _english_extras(shot: dict) -> tuple[str, str]:
    chars = [c for c in (shot.get("characters_en") or []) if c]
    char_part = ("Keep character appearance consistent across shots: " + "; ".join(chars) + ".") if chars else ""
    scene_en = (shot.get("scene_en") or "").strip().rstrip(".")
    scene_part = f"Setting: {scene_en}." if scene_en else ""
    return char_part, scene_part


def _english_warnings(shot: dict, has_english: bool) -> list[str]:
    out = [] if has_english else [NO_ENGLISH_WARNING]
    out.extend(shot.get("asset_warnings") or [])
    return out


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 3]
    for sep in (". ", "; ", ", "):
        idx = cut.rfind(sep)
        if idx > limit * 0.6:
            return cut[: idx + 1].rstrip(",; ") + ("" if cut[idx] == "." else ".")
    return cut.rstrip() + "..."


def _truncate_words(text: str, max_words: int) -> str:
    words = text.split()
    if len(words) <= max_words:
        return text
    clipped = " ".join(words[:max_words])
    idx = clipped.rfind(". ")
    return clipped[: idx + 1] if idx > len(clipped) * 0.6 else clipped.rstrip(",;") + "."


def _join(*parts: str) -> str:
    return " ".join(p.strip() for p in parts if p and p.strip())


class ModelAdapter(Protocol):
    provider: str
    model_key: str
    template_version: str

    def compile(self, shot: dict, capabilities: dict) -> dict: ...
    def validate(self, shot: dict, capabilities: dict) -> list[dict]: ...


def _char_names(shot: dict) -> list[str]:
    return list(shot.get("character_names") or [])


def _ref_images(shot: dict) -> list[dict]:
    return [a for a in (shot.get("base_required_assets") or []) if a.get("type") == "shot_reference_image"]


def _has_first_last_intent(shot: dict) -> bool:
    roles = set(shot.get("reference_roles") or [])
    if "first_frame" in roles and "last_frame" in roles:
        return True
    text = (shot.get("action") or "") + " " + (shot.get("director_notes") or "")
    return any(k in text for k in ("首尾帧", "首帧和尾帧", "首帧与尾帧", "first and last frame", "first_frame+last_frame"))


def _shot_vocabulary(shot: dict) -> str:
    size_map = {
        "extreme_wide": "Extreme wide establishing shot", "wide": "Wide shot", "medium": "Medium shot",
        "close_up": "Close-up shot", "extreme_close_up": "Extreme close-up", "custom": "Custom framing shot",
    }
    angle_map = {
        "eye_level": "at eye level", "low_angle": "from a low angle", "high_angle": "from a high angle",
        "overhead": "from directly overhead", "dutch": "with a dutch-angle tilt", "custom": "with custom camera angle",
    }
    motion_map = {
        "static": "locked-off static camera", "pan": "smooth horizontal pan", "tilt": "vertical tilt",
        "dolly_in": "slow dolly-in camera push", "dolly_out": "smooth dolly-out pull back",
        "tracking": "tracking shot following the subject", "handheld": "subtle handheld camera movement",
        "custom": "purposeful camera movement",
    }
    s = size_map.get(shot.get("shot_size", "medium"), shot.get("shot_size", "Medium shot"))
    a = angle_map.get(shot.get("camera_angle", "eye_level"), shot.get("camera_angle", ""))
    m = motion_map.get(shot.get("camera_motion", "static"), shot.get("camera_motion", ""))
    return f"{s}, {m}, framed {a}."


def _size_label(shot: dict) -> str:
    return {
        "extreme_wide": "Extreme wide establishing shot", "wide": "Wide shot", "medium": "Medium shot",
        "close_up": "Close-up shot", "extreme_close_up": "Extreme close-up shot", "custom": "Custom framing shot",
    }.get(shot.get("shot_size", "medium"), "Medium shot")


class GeminiOmniFlashAdapter:
    """Gemini Omni 1.2 Flash (gemini-omni-1.2-flash), verified against https://ai.google.dev/gemini-api/docs/omni on 2026-12-30."""
    provider = "google_gemini"
    model_key = "gemini-omni-1.2-flash"
    template_version = "omni-1.2-v1"

    def compile(self, shot: dict, capabilities: dict) -> dict:
        constraints = capabilities.get("constraints") or {}
        caps = capabilities.get("capabilities") or {}
        warnings = self.validate(shot, capabilities)
        issues = capabilities.get("_compat_issues") or []
        for i in issues:
            if i["severity"] == "warning":
                warnings.append(f"[{i['code']}] {i['explanation']}")

        visual, has_en = _core_visual(shot)
        warnings.extend(_english_warnings(shot, has_en))
        char_part, scene_part = _english_extras(shot)
        lead = _shot_vocabulary(shot) if _needs_camera_vocab(visual, has_en) else ""
        # Gemini Omni guide (aistudio.google.com/docs/omni): one descriptive natural-language paragraph ordered
        # subject/scene -> action -> camera -> lighting/mood -> style; describe the role of every media input in
        # plain natural language (no control tags such as <FIRST_FRAME>).
        camera_part = f"Camera: {_motion_phrase(shot)}." if not lead else ""
        media_part = " ".join(_media_role_sentences(shot))
        mood_part = "Lighting and mood: natural cinematic lighting, a coherent color palette and an atmosphere that matches the scene."
        style_part = "Style: photorealistic cinematic film look, smooth natural motion, fine detail and consistent character appearance."
        audio_part = "Audio: natural synchronized ambient sound matching the scene; no on-screen text, captions or subtitles." if caps.get("native_audio") is True else "No on-screen text, captions or subtitles."
        prompt = _join(lead, visual + ".", char_part, scene_part, camera_part, media_part, mood_part, style_part, audio_part)

        suggested: dict[str, Any] = {}
        duration_range = constraints.get("duration_ms_range")
        dur = shot.get("duration_ms", 5000)
        if isinstance(duration_range, list) and len(duration_range) == 2 and duration_range[0] <= dur <= duration_range[1] and dur % 1000 == 0:
            suggested["duration"] = f"{dur // 1000}s"

        ratios = constraints.get("aspect_ratios")
        proj_ratio = shot.get("aspect_ratio") or "16:9"
        if isinstance(ratios, list) and proj_ratio in ratios:
            suggested["aspect_ratio"] = proj_ratio

        res = constraints.get("resolutions")
        if isinstance(res, list) and "720p" in res:
            suggested["resolution"] = "720p"

        required_assets = list(shot.get("base_required_assets") or [])
        response_format = {"type": "video", **suggested}

        return {
            "template_version": self.template_version,
            "positive_prompt": prompt,
            "negative_prompt": None,  # Not documented as a response_format parameter on this endpoint
            "required_assets": required_assets,
            "suggested_parameters": {"response_format": response_format, "model": "gemini-omni-1.2-flash"},
            "warnings": list(dict.fromkeys(warnings)),
            "adapter_used": f"{self.provider}/{self.model_key}:{self.template_version}",
        }

    def validate(self, shot: dict, capabilities: dict) -> list[str]:
        warnings: list[str] = []
        constraints = capabilities.get("constraints") or {}
        dur = shot.get("duration_ms", 5000)
        fl_max = constraints.get("first_last_frame_max_duration_ms")
        if isinstance(fl_max, (int, float)) and _has_first_last_intent(shot) and dur > fl_max:
            warnings.append(f"[FIRST_LAST_FRAME_DURATION_LIMIT] 首尾帧插值最长支持 {fl_max / 1000:g} 秒，当前镜头 {dur / 1000:g} 秒超限（API 会返回 invalid argument），请缩短或改为单首帧参考")
        max_refs = constraints.get("reference_image_max_count")
        n_imgs = len(_ref_images(shot))
        if isinstance(max_refs, int) and n_imgs > max_refs:
            warnings.append(f"[REFERENCE_IMAGE_COUNT_LIMIT] Omni 最多使用 {max_refs} 张参考图，该镜头有 {n_imgs} 张，请在分镜编辑器里精简或调整顺序")
        elif isinstance(max_refs, int) and len(_char_names(shot)) > max_refs:
            warnings.append(f"[REFERENCE_IMAGE_COUNT_LIMIT] 参考图最多 {max_refs} 张，请精简引用角色")
        return warnings


class Seedance20Adapter:
    """Volcengine Ark Seedance 2.0 (doubao-seedance-2-0-260128), verified on https://www.volcengine.com/docs/82379/1520757 (2026-12-30)."""
    provider = "volcengine_ark"
    model_key = "doubao-seedance-2-0-260128"
    template_version = "seedance-2.0-v1"

    def compile(self, shot: dict, capabilities: dict) -> dict:
        constraints = capabilities.get("constraints") or {}
        caps = capabilities.get("capabilities") or {}
        warnings = self.validate(shot, capabilities)
        for i in capabilities.get("_compat_issues") or []:
            if i["severity"] == "warning":
                warnings.append(f"[{i['code']}] {i['explanation']}")

        visual, has_en = _core_visual(shot)
        warnings.extend(_english_warnings(shot, has_en))
        # Seedance 2.0 official guide (Volcengine Ark): subject binding -> per-shot block
        # (shot size / camera move -> subject action, posture and micro-expression -> spatial change -> audio),
        # no hard timestamps, one camera move per shot, ending with quality/style and negative constraints.
        chars = [c for c in (shot.get("characters_en") or []) if c]
        scene_en = (shot.get("scene_en") or "").strip().rstrip(".")
        motion = _motion_phrase(shot)
        parts: list[str] = []
        if chars:
            binds = "; ".join(f"<Subject {i}> is {c.rstrip('.')}" for i, c in enumerate(chars[:4], 1))
            parts.append(f"Subject binding: {binds}.")
        vision_lines = _vision_sentences(shot)
        if vision_lines:
            parts.append(" ".join(vision_lines))
        shot_parts = [f"Shot 1: {_size_label(shot)}, {motion}.", visual + "."]
        if chars:
            labels = ", ".join(f"<Subject {i}>" for i in range(1, min(len(chars), 4) + 1))
            shot_parts.append(f"Subjects: {labels}; keep their appearance and styling consistent with the references.")
        if scene_en:
            shot_parts.append(f"Scene: {scene_en}.")
        shot_parts.append(
            "Action detail: limb movement, posture, hand gestures, gaze direction and facial micro-expressions, "
            "with a clear spatial and positional change through the shot."
        )
        if caps.get("native_audio") is True:
            shot_parts.append("Audio: synchronized natural ambient sound and subtle foley matching the action.")
        parts.append(" ".join(shot_parts))
        parts.append(
            "Quality and style: cinematic photorealistic look, natural lighting, rich detail, sharp focus, smooth motion. "
            "Constraints: no subtitles, no captions, no watermark, no logo, no extra or duplicated characters."
        )
        prompt = " ".join(parts)

        suggested: dict[str, Any] = {"model": "doubao-seedance-2-0-260128"}
        content: list[dict] = [{"type": "text", "text": prompt}]
        dur = shot.get("duration_ms", 5000)
        duration_range = constraints.get("duration_ms_range")
        if isinstance(duration_range, list) and len(duration_range) == 2 and duration_range[0] <= dur <= duration_range[1] and dur % 1000 == 0:
            suggested["duration"] = dur // 1000

        ratios = constraints.get("aspect_ratios")
        proj_ratio = shot.get("aspect_ratio") or "16:9"
        if isinstance(ratios, list) and proj_ratio in ratios:
            suggested["ratio"] = proj_ratio

        res = constraints.get("resolutions")
        if isinstance(res, list) and "720p" in res:
            suggested["resolution"] = "720p"
        if caps.get("native_audio") is True:
            suggested["generate_audio"] = True

        required_assets = list(shot.get("base_required_assets") or [])
        # Ark API uses content items with role: first_frame / last_frame / reference_image (mutually exclusive modes).
        imgs = _ref_images(shot)
        by_role = {r: next((a for a in imgs if a.get("role") == r), None) for r in ("first_frame", "last_frame")}
        if _has_first_last_intent(shot):
            for role in ("first_frame", "last_frame"):
                a = by_role[role]
                url = f"<上传镜头参考图「{a['name']}」后的图片 URL>" if a else f"<用户提供{'首' if role == 'first_frame' else '尾'}帧图URL>"
                content.append({"type": "image_url", "role": role, "image_url": {"url": url}})
            suggested["content_mode"] = "首尾帧模式（content 中 role=first_frame / last_frame）"
        elif imgs and caps.get("reference_images") is True:
            for a in imgs:
                content.append({"type": "image_url", "role": "reference_image", "image_url": {"url": f"<上传镜头参考图「{a['name']}」后的图片 URL>"}})
            suggested["content_mode"] = f"参考图模式（content 中 {len(imgs)} 张 role='reference_image'，来自分镜编辑器的镜头参考图）"
        elif required_assets and caps.get("reference_images") is True:
            suggested["content_mode"] = f"全模态参考图模式（content 中图片 role='reference_image'，本镜头 {len(required_assets)} 项参考；注意不可与首尾帧角色混用）"

        suggested["content"] = content
        return {
            "template_version": self.template_version,
            "positive_prompt": prompt,
            "negative_prompt": None,  # Ark Seedance 2.0 API does not list a negative_prompt parameter in official doc
            "required_assets": required_assets,
            "suggested_parameters": suggested,
            "warnings": list(dict.fromkeys(warnings)),
            "adapter_used": f"{self.provider}/{self.model_key}:{self.template_version}",
        }

    def validate(self, shot: dict, capabilities: dict) -> list[str]:
        warnings: list[str] = []
        dur = shot.get("duration_ms", 5000)
        duration_range = (capabilities.get("constraints") or {}).get("duration_ms_range")
        if isinstance(duration_range, list) and len(duration_range) == 2:
            if dur % 1000 != 0:
                warnings.append(f"[DURATION_NOT_WHOLE_SECOND] Seedance duration 参数为整数秒，当前 {dur}ms 不是整秒，导出后需在平台指定整数秒或使用 -1 智能时长")
            elif not (duration_range[0] <= dur <= duration_range[1]):
                warnings.append(f"[DURATION_OUT_OF_RANGE] Seedance 2.0 时长支持 {duration_range[0] // 1000}~{duration_range[1] // 1000} 秒，当前 {dur / 1000:g} 秒超出范围（不会自动裁剪原镜头）")
        if _has_first_last_intent(shot) and len(shot.get("base_required_assets") or []) > 0:
            warnings.append("[SEEDANCE_MODE_MUTEX] 首尾帧模式与参考图全模态模式在 Seedance API 中互斥不可混用：若严格使用首尾帧，请移除镜头参考图绑定或改在提示词描述角色")
        return warnings


ASPECT_TO_RUNWAY_RATIO = {
    "16:9": "1280:720", "9:16": "720:1280", "1:1": "960:960",
}


class RunwayGen45Adapter:
    """Runway Dev API gen4.5 (POST https://api.dev.runwayml.com/v1/text_to_video).

    Verified from official OpenAPI https://docs.dev.runwayml.com/openapi.json on 2026-12-30:
    - Required fields: promptText (1..1000 chars), ratio, duration (integer 2..10s), model ('gen4.5').
    - gen4.5 text_to_video ratio enum: ['1280:720', '720:1280'].
    - Header X-Runway-Version: '2024-11-06' required.
    """
    provider = "runway"
    model_key = "gen4.5"
    template_version = "runway-gen4.5-v1"

    def compile(self, shot: dict, capabilities: dict) -> dict:
        constraints = capabilities.get("constraints") or {}
        warnings = self.validate(shot, capabilities)
        for i in capabilities.get("_compat_issues") or []:
            if i["severity"] == "warning" and i["code"] not in ("DURATION_NOT_IN_SUPPORTED_LIST",):
                warnings.append(f"[{i['code']}] {i['explanation']}")

        visual, has_en = _core_visual(shot)
        warnings.extend(_english_warnings(shot, has_en))
        char_part, scene_part = _english_extras(shot)
        # Runway gen4.5 prompt guide: visual description (subject appearance, environment, lighting) + motion
        # description (subject movement and camera) + temporal progression; positive phrasing; promptText <= 1000 chars.
        camera = _motion_phrase(shot)
        head = f"{camera[0].upper() + camera[1:]}: {visual}."
        vision_part = " ".join(_vision_sentences(shot))
        temporal = (
            "As the shot progresses, the movement unfolds smoothly and continuously with natural body motion, "
            "consistent lighting and a steadily evolving composition."
        )
        prompt = _truncate(_join(head, char_part, scene_part, vision_part, temporal), 1000)

        suggested: dict[str, Any] = {"model": "gen4.5"}
        dur_ms = shot.get("duration_ms", 5000)
        if dur_ms % 1000 == 0 and 2000 <= dur_ms <= 10000:
            suggested["duration"] = dur_ms // 1000
        ratios = constraints.get("aspect_ratios") or []
        proj_ratio = shot.get("aspect_ratio") or "16:9"
        if proj_ratio in ratios and proj_ratio in ASPECT_TO_RUNWAY_RATIO:
            suggested["ratio"] = ASPECT_TO_RUNWAY_RATIO[proj_ratio]

        required_assets = list(shot.get("base_required_assets") or [])
        return {
            "template_version": self.template_version,
            "positive_prompt": prompt,
            "negative_prompt": None,  # gen4.5 text_to_video schema does not define negativePrompt
            "required_assets": required_assets,
            "suggested_parameters": suggested,
            "warnings": list(dict.fromkeys(warnings)),
            "adapter_used": f"{self.provider}/{self.model_key}:{self.template_version}",
        }

    def validate(self, shot: dict, capabilities: dict) -> list[str]:
        warnings: list[str] = []
        constraints = capabilities.get("constraints") or {}
        dur = shot.get("duration_ms", 5000)
        dr = constraints.get("duration_ms_range")
        if isinstance(dr, list) and len(dr) == 2:
            if not (dr[0] <= dur <= dr[1]) or dur % 1000 != 0:
                warnings.append(f"[DURATION_OUT_OF_RANGE] Runway gen4.5 text_to_video duration 必须为 {dr[0] // 1000}~{dr[1] // 1000} 整秒整数，当前 {dur / 1000:g} 秒")
        proj_ratio = shot.get("aspect_ratio") or "16:9"
        ar = constraints.get("aspect_ratios") or []
        # text_to_video only lists 1280:720 / 720:1280 (16:9 and 9:16); 1:1 only listed on image_to_video for other models
        if ar and proj_ratio not in ar:
            warnings.append(f"[ASPECT_RATIO_UNSUPPORTED] Runway gen4.5 文生视频 ratio 枚举为 1280:720 与 720:1280，当前项目画幅 {proj_ratio} 不在内")
        return warnings


class Kling30Adapter:
    """Kling 3.0 Open Platform API (POST /text-to-video/kling-3.0 and image-to-video).

    Verified via official docs rendered in browser on 2026-12-30:
    https://kling.ai/document-api/api/video/3-0-omni/text-to-video
    https://kling.ai/document-api/api/video/3-0-omni/image-to-video
    """
    provider = "kling"
    model_key = "kling-3.0"
    template_version = "kling-3.0-v1"

    def compile(self, shot: dict, capabilities: dict) -> dict:
        constraints = capabilities.get("constraints") or {}
        caps = capabilities.get("capabilities") or {}
        warnings = self.validate(shot, capabilities)
        for i in capabilities.get("_compat_issues") or []:
            if i["severity"] == "warning" and i["code"] not in ("DURATION_OUT_OF_RANGE",):
                warnings.append(f"[{i['code']}] {i['explanation']}")

        visual, has_en = _core_visual(shot)
        warnings.extend(_english_warnings(shot, has_en))
        char_part, scene_part = _english_extras(shot)
        lead = _shot_vocabulary(shot) if _needs_camera_vocab(visual, has_en) else ""
        # Kling 3.0 guide: subject + action -> details -> lighting -> one camera move per shot -> style; prompt <= 2500 chars.
        vision_part = " ".join(_vision_sentences(shot))
        prompt = _truncate(_join(
            lead, visual + ".", char_part, scene_part, vision_part,
            f"Camera movement: {_motion_phrase(shot)}.",
            "Style: cinematic, photorealistic, natural lighting, rich texture, smooth natural motion and consistent character identity.",
        ), 2500)

        settings_obj: dict[str, Any] = {}
        durations = constraints.get("durations_ms")
        dur_ms = shot.get("duration_ms", 5000)
        if isinstance(durations, list) and dur_ms in durations:
            settings_obj["duration"] = dur_ms // 1000

        ratios = constraints.get("aspect_ratios") or []
        proj_ratio = shot.get("aspect_ratio") or "16:9"
        if proj_ratio in ratios:
            settings_obj["aspect_ratio"] = proj_ratio

        res_list = constraints.get("resolutions") or []
        if "720p" in res_list:
            settings_obj["resolution"] = "720p"
        if caps.get("native_audio") is True:
            settings_obj["audio"] = "native"
        if shot.get("single_shot", True):
            # CinePilot shots are individual shots by default; avoid multi-shot output surprises.
            settings_obj["multi_shot"] = False

        required_assets = list(shot.get("base_required_assets") or [])
        return {
            "template_version": self.template_version,
            "positive_prompt": prompt,
            "negative_prompt": None,  # Kling 3.0 prompt field holds both positive and negative descriptions per official doc
            "required_assets": required_assets,
            "suggested_parameters": {"endpoint_path": "/text-to-video/kling-3.0", "prompt": prompt, "settings": settings_obj},
            "warnings": list(dict.fromkeys(warnings)),
            "adapter_used": f"{self.provider}/{self.model_key}:{self.template_version}",
        }

    def validate(self, shot: dict, capabilities: dict) -> list[str]:
        warnings: list[str] = []
        constraints = capabilities.get("constraints") or {}
        dur = shot.get("duration_ms", 5000)
        durations = constraints.get("durations_ms")
        if isinstance(durations, list) and dur not in durations:
            warnings.append(f"[DURATION_NOT_IN_LIST] Kling 3.0 duration 支持 {durations[0] // 1000}~{durations[-1] // 1000} 整秒枚举，当前 {dur / 1000:g} 秒")
        return warnings


LTX_NEGATIVE = "worst quality, low quality, inconsistent motion, blurry, jittery, distorted, deformed anatomy, flickering, watermark, on-screen text, subtitles"
LTX_CANVAS = {"16:9": [1280, 704], "9:16": [704, 1280]}


class LtxLocalAdapter:
    """Local LTX-2.x via ComfyUI. Lightricks prompting guide: one flowing, literal English paragraph that starts with the
    main action, then movement details, appearance, environment, camera and lighting; keep it within ~200 words.
    Frame count follows the 8n+1 grid at the model fps."""
    provider = "ltxv_local"

    def __init__(self, model_key: str, template_version: str):
        self.model_key = model_key
        self.template_version = template_version

    def compile(self, shot: dict, capabilities: dict) -> dict:
        constraints = capabilities.get("constraints") or {}
        caps = capabilities.get("capabilities") or {}
        warnings = self.validate(shot, capabilities)
        visual, has_en = _core_visual(shot)
        warnings.extend(_english_warnings(shot, has_en))
        char_part, scene_part = _english_extras(shot)
        tail = f"The camera uses a {_motion_phrase(shot)}." if _needs_camera_vocab(visual, has_en) else ""
        audio = "Ambient natural sound matches the scene." if caps.get("native_audio") is True else ""
        vision_part = " ".join(_vision_sentences(shot))
        # Lightricks LTX-2.x guide: one flowing English paragraph — action, details, appearance, environment, camera, lighting.
        prompt = _truncate_words(_join(visual + ".", char_part, scene_part, vision_part, tail, audio), 220)

        fps = int(constraints.get("fps") or 24)
        dur = int(shot.get("duration_ms", 4000))
        n = max(1, round((dur / 1000 * fps - 1) / 8))
        frames = 8 * n + 1
        ratio = shot.get("aspect_ratio") or "16:9"
        suggested: dict[str, Any] = {"fps": fps, "length": frames, "frame_rule": "8n+1"}
        if ratio in LTX_CANVAS:
            suggested["width"], suggested["height"] = LTX_CANVAS[ratio]
            suggested["low_vram_size"] = [640, 352] if ratio == "16:9" else [352, 640]
        return {
            "template_version": self.template_version,
            "positive_prompt": prompt,
            "negative_prompt": LTX_NEGATIVE,
            "required_assets": list(shot.get("base_required_assets") or []),
            "suggested_parameters": suggested,
            "warnings": list(dict.fromkeys(warnings)),
            "adapter_used": f"{self.provider}/{self.model_key}:{self.template_version}",
        }

    def validate(self, shot: dict, capabilities: dict) -> list[str]:
        ratio = shot.get("aspect_ratio") or "16:9"
        ratios = (capabilities.get("constraints") or {}).get("aspect_ratios") or []
        if ratios and ratio not in ratios:
            return [f"[ASPECT_RATIO_UNSUPPORTED] LTX 本地工作流建议使用 {' / '.join(ratios)}，当前项目画幅 {ratio}"]
        return []


class MiniMaxH3LocalAdapter:
    """Local MiniMax H3 (ComfyUI open weights or tela serve). Descriptive English paragraph; 24fps, 17k+5 frame grid."""

    def __init__(self, provider: str, model_key: str, template_version: str):
        self.provider = provider
        self.model_key = model_key
        self.template_version = template_version

    def compile(self, shot: dict, capabilities: dict) -> dict:
        from app.services.h3_prompt import build_h3_prompt

        constraints = capabilities.get("constraints") or {}
        warnings = self.validate(shot, capabilities)
        visual, has_en = _core_visual(shot)
        warnings.extend(_english_warnings(shot, has_en))

        fps = int(constraints.get("fps") or 24)
        dur = int(shot.get("duration_ms", 5000))
        k = max(1, round((dur / 1000 * fps - 5) / 17))
        frames = 17 * k + 5
        lo = constraints.get("min_frames_local") or (constraints.get("length_frames_range") or [None])[0]
        hi = constraints.get("max_frames") or (constraints.get("length_frames_range") or [None, None])[-1]
        if lo and frames < lo:
            frames = lo if (lo - 5) % 17 == 0 else 17 * ((lo - 5) // 17 + 1) + 5
        if hi and frames > hi:
            frames = 17 * ((hi - 5) // 17) + 5

        # Official H3 templates: base modes (T2VA / I2VA / FL2VA / L2VA) use the three-field structure,
        # Ref2VA (reference images present) uses the six-section structure.
        roles = list(shot.get("reference_roles") or [])
        has_first = "first_frame" in roles
        has_last = "last_frame" in roles
        refs_vision = [r for r in (shot.get("reference_vision") or []) if isinstance(r, dict)]
        if has_first or has_last:
            mode = "fl2va"
        elif any(r.get("role") == "reference" for r in refs_vision) or "reference" in roles:
            mode = "ref2va"
        else:
            mode = "t2va"
        if mode == "ref2va":
            # Align <Picture N> labels with the shot's reference images (captions may be missing for some/all)
            placeholder = {"role": "reference", "summary": "", "subjects": [], "scene": "", "lighting": "", "style": "", "description_en": ""}
            asset_refs = [a for a in (shot.get("base_required_assets") or []) if a.get("type") == "shot_reference_image"]
            ordinary = [a for a in asset_refs if a.get("role") == "reference"] or asset_refs
            ordinary = ordinary[:3]
            by_id = {e.get("id"): e for e in refs_vision if e.get("id")}
            if any(e.get("id") for e in refs_vision) and ordinary:
                refs_vision = [by_id.get(a.get("id")) or dict(placeholder, id=a.get("id")) for a in ordinary]
            else:
                existing = [e for e in refs_vision if e.get("role") == "reference"] or refs_vision
                n = min(3, max(len(ordinary), len(existing)))
                refs_vision = (existing + [dict(placeholder) for _ in range(max(0, n - len(existing)))])[:3]
        prompt = build_h3_prompt(
            visual_en=visual,
            characters_en=[c for c in (shot.get("characters_en") or []) if c],
            scene_en=(shot.get("scene_en") or "").strip(),
            shot_size=shot.get("shot_size") or "medium",
            camera_angle=shot.get("camera_angle") or "eye_level",
            camera_motion=shot.get("camera_motion") or "static",
            mode=mode, has_first=has_first, has_last=has_last,
            duration_s=frames / float(fps or 24),
            refs_vision=refs_vision,
            first_frame_en=shot.get("first_frame_en") or "",
            last_frame_en=shot.get("last_frame_en") or "",
        )

        ratio = shot.get("aspect_ratio") or "16:9"
        suggested: dict[str, Any] = {"fps": fps, "length": frames, "frame_rule": "17k+5"}
        canvas = (constraints.get("native_canvas") or {}).get(ratio)
        if canvas:
            suggested["width"], suggested["height"] = canvas
        return {
            "template_version": self.template_version,
            "positive_prompt": prompt,
            "negative_prompt": None,
            "required_assets": list(shot.get("base_required_assets") or []),
            "suggested_parameters": suggested,
            "warnings": list(dict.fromkeys(warnings)),
            "adapter_used": f"{self.provider}/{self.model_key}:{self.template_version}",
        }

    def validate(self, shot: dict, capabilities: dict) -> list[str]:
        ratio = shot.get("aspect_ratio") or "16:9"
        ratios = (capabilities.get("constraints") or {}).get("aspect_ratios") or []
        if ratios and ratio not in ratios:
            return [f"[ASPECT_RATIO_UNSUPPORTED] MiniMax H3 支持 {' / '.join(ratios)}，当前项目画幅 {ratio}"]
        return []


ADAPTERS: dict[tuple[str, str], ModelAdapter] = {
    (GeminiOmniFlashAdapter.provider, GeminiOmniFlashAdapter.model_key): GeminiOmniFlashAdapter(),
    (Seedance20Adapter.provider, Seedance20Adapter.model_key): Seedance20Adapter(),
    (RunwayGen45Adapter.provider, RunwayGen45Adapter.model_key): RunwayGen45Adapter(),
    (Kling30Adapter.provider, Kling30Adapter.model_key): Kling30Adapter(),
    ("ltxv_local", "ltx-2.3"): LtxLocalAdapter("ltx-2.3", "ltx-2.3-local-v1"),
    ("ltxv_local", "ltx-2.5"): LtxLocalAdapter("ltx-2.5", "ltx-2.5-local-v1"),
    ("minimax_local", "minimax-h3"): MiniMaxH3LocalAdapter("minimax_local", "minimax-h3", "minimax-h3-local-v1"),
    ("minimax_tela", "minimax-h3-tela"): MiniMaxH3LocalAdapter("minimax_tela", "minimax-h3-tela", "minimax-h3-tela-v1"),
}


def get_model_adapter(provider: str, model_key: str) -> ModelAdapter | None:
    return ADAPTERS.get((provider, model_key))
