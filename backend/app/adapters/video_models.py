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

from typing import Any, Protocol


class ModelAdapter(Protocol):
    provider: str
    model_key: str
    template_version: str

    def compile(self, shot: dict, capabilities: dict) -> dict: ...
    def validate(self, shot: dict, capabilities: dict) -> list[dict]: ...


def _char_names(shot: dict) -> list[str]:
    return list(shot.get("character_names") or [])


def _has_first_last_intent(shot: dict) -> bool:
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

        scene_part = f"Setting: {shot['scene_name']}." if shot.get("scene_name") else ""
        chars = _char_names(shot)
        char_part = f"Characters to keep consistent: {', '.join(chars)}." if chars else ""
        audio_part = " Include natural synchronized sound or ambient audio matching the scene."
        if caps.get("native_audio") is not True:
            audio_part = ""
        mood = f" Mood and narrative intent: {shot['narrative_purpose']}." if shot.get("narrative_purpose") else ""
        notes = f" Additional direction: {shot['director_notes']}." if shot.get("director_notes") else ""

        prompt = " ".join(x for x in [
            f"{_shot_vocabulary(shot)} Action: {shot.get('action', '').strip()}.",
            scene_part, char_part, mood, audio_part.strip(), notes,
        ] if x)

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
        if isinstance(max_refs, int) and len(_char_names(shot)) > max_refs:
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

        scene_part = f"场景：{shot['scene_name']}。" if shot.get("scene_name") else ""
        chars = _char_names(shot)
        char_part = f"角色外观保持一致（{', '.join(chars)}）。" if chars else ""
        mood = f"情绪与叙事目的：{shot['narrative_purpose']}。" if shot.get("narrative_purpose") else ""
        notes = f"补充要求：{shot['director_notes']}。" if shot.get("director_notes") else ""

        size_cn = {
            "extreme_wide": "大远景", "wide": "全景", "medium": "中景",
            "close_up": "特写", "extreme_close_up": "大特写", "custom": "自定义景别",
        }.get(shot.get("shot_size", "medium"), "中景")
        motion_cn = {
            "static": "固定机位", "pan": "横摇运镜", "tilt": "俯仰运镜", "dolly_in": "缓慢推镜",
            "dolly_out": "拉远运镜", "tracking": "跟拍运镜", "handheld": "手持微晃运镜", "custom": "自定义运镜",
        }.get(shot.get("camera_motion", "static"), "固定机位")

        prompt = (
            f"{size_cn}，{motion_cn}。{shot.get('action', '').strip()}。"
            f"{scene_part}{char_part}{mood}{notes}"
        ).strip()
        if caps.get("native_audio") is True:
            prompt += " 画面氛围音效自然贴合场景。"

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
        if _has_first_last_intent(shot):
            content.append({"type": "image_url", "role": "first_frame", "image_url": {"url": "<用户提供首帧图URL>"}})
            content.append({"type": "image_url", "role": "last_frame", "image_url": {"url": "<用户提供尾帧图URL>"}})
            suggested["content_mode"] = "首尾帧模式（content 中 role=first_frame / last_frame）"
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

        scene_part = f" Setting: {shot['scene_name']}." if shot.get("scene_name") else ""
        mood = f" Mood: {shot['narrative_purpose']}." if shot.get("narrative_purpose") else ""
        notes = f" {shot['director_notes']}." if shot.get("director_notes") else ""
        prompt = f"{_shot_vocabulary(shot)} {shot.get('action', '').strip()}.{scene_part}{mood}{notes}".strip()
        if len(prompt) > 1000:
            prompt = prompt[:997] + "..."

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

        size_cn = {
            "extreme_wide": "大远景", "wide": "全景", "medium": "中景",
            "close_up": "特写", "extreme_close_up": "大特写", "custom": "自定义景别",
        }.get(shot.get("shot_size", "medium"), "中景")
        scene_part = f"场景：{shot['scene_name']}。" if shot.get("scene_name") else ""
        mood = f"氛围：{shot['narrative_purpose']}。" if shot.get("narrative_purpose") else ""
        prompt = f"{size_cn}。{shot.get('action', '').strip()}。{scene_part}{mood}".strip()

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


ADAPTERS: dict[tuple[str, str], ModelAdapter] = {
    (GeminiOmniFlashAdapter.provider, GeminiOmniFlashAdapter.model_key): GeminiOmniFlashAdapter(),
    (Seedance20Adapter.provider, Seedance20Adapter.model_key): Seedance20Adapter(),
    (RunwayGen45Adapter.provider, RunwayGen45Adapter.model_key): RunwayGen45Adapter(),
    (Kling30Adapter.provider, Kling30Adapter.model_key): Kling30Adapter(),
}


def get_model_adapter(provider: str, model_key: str) -> ModelAdapter | None:
    return ADAPTERS.get((provider, model_key))
