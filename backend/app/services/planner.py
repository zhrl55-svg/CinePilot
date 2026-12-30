"""Story -> Scene -> Shot hierarchical planning, JSON Schema validation, and job execution (T204)."""
import json
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError

ALLOWED_SIZES = {"extreme_wide", "wide", "medium", "close_up", "extreme_close_up", "custom"}
ALLOWED_ANGLES = {"eye_level", "low_angle", "high_angle", "overhead", "dutch", "custom"}
ALLOWED_MOTIONS = {"static", "pan", "tilt", "dolly_in", "dolly_out", "tracking", "handheld", "custom"}


class PlannedShot(BaseModel):
    model_config = ConfigDict(extra="ignore")
    scene_label: str = ""
    shot_size: str = "medium"
    camera_angle: str = "eye_level"
    camera_motion: str = "static"
    action: str = Field(min_length=1, max_length=2000)
    visual_prompt: str = Field(default="", max_length=3000)
    narrative_purpose: str = ""
    duration_ms: int = Field(default=5000, gt=0, le=600000)


class PlannedStoryboard(BaseModel):
    model_config = ConfigDict(extra="ignore")
    story_summary: str = ""
    scenes: list[dict] = Field(default_factory=list)
    shots: list[PlannedShot] = Field(min_length=1, max_length=100)


SYSTEM_PROMPT = (
    "你是专业分镜导演。请先提炼故事概要，再划分场景，最后输出镜头列表。"
    "只输出一个合法 JSON 对象，顶层字段为 story_summary(string)、scenes(array)、shots(array)。"
    "shots 每项包含 scene_label, shot_size(extreme_wide|wide|medium|close_up|extreme_close_up), "
    "camera_angle(eye_level|low_angle|high_angle|overhead|dutch), camera_motion(static|pan|tilt|dolly_in|dolly_out|tracking|handheld), "
    "action, narrative_purpose, duration_ms(整数毫秒,>0,<=600000)。"
)


def extract_json(raw: str) -> dict:
    text = raw.strip()
    if "```" in text:
        m = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
        if m:
            text = m.group(1).strip()
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"LLM 返回内容不是合法 JSON：{exc.msg}") from exc
    if not isinstance(obj, dict):
        raise ValueError("LLM 返回 JSON 顶层不是对象")
    return obj


def generate_storyboard_draft(
    provider,
    script_content: str,
    target_shot_count: int,
    *,
    timeout_s: float = 30.0,
    max_retries: int = 2,
    cancel_check=None,
) -> dict:
    import time

    from app.adapters.llm import LLMError
    user_prompt = (
        f"任务：根据以下中文剧本/歌词生成分镜草稿。\n"
        f"目标镜头数：{target_shot_count}\n"
        f"原始剧本：\n{script_content}"
    )
    last_error = "未知解析错误"
    for attempt in range(max_retries + 1):
        if cancel_check and cancel_check():
            raise InterruptedError("JOB_CANCELLED")
        try:
            raw = provider.complete(SYSTEM_PROMPT, user_prompt, timeout_s=timeout_s)
        except LLMError as exc:
            last_error = str(exc)
            if attempt < max_retries:
                time.sleep(min(0.2, 0.05 * (2 ** attempt)))
                continue
            raise RuntimeError(f"LLM 调用失败（重试 {max_retries} 次后放弃）：{last_error}") from exc

        try:
            parsed = PlannedStoryboard.model_validate(extract_json(raw))
            # Sanitize enumerations to allowed set (fallback to custom-safe defaults rather than inventing)
            shots_out = []
            for s in parsed.shots[:100]:
                shots_out.append({
                    "scene_label": s.scene_label,
                    "shot_size": s.shot_size if s.shot_size in ALLOWED_SIZES else "medium",
                    "camera_angle": s.camera_angle if s.camera_angle in ALLOWED_ANGLES else "eye_level",
                    "camera_motion": s.camera_motion if s.camera_motion in ALLOWED_MOTIONS else "static",
                    "action": s.action.strip(),
                    "visual_prompt": s.visual_prompt.strip(),
                    "narrative_purpose": s.narrative_purpose,
                    "duration_ms": s.duration_ms,
                })
            return {"story_summary": parsed.story_summary, "scenes": parsed.scenes, "shots": shots_out}
        except (ValueError, ValidationError) as exc:
            last_error = str(exc).splitlines()[0]
            if attempt < max_retries:
                user_prompt += "\n上次输出未通过 JSON Schema 校验，请务必输出符合要求的纯 JSON 对象。"
                time.sleep(min(0.2, 0.05 * (2 ** attempt)))
                continue
            raise RuntimeError(f"LLM 分镜 JSON Schema 校验失败（重试 {max_retries} 次后放弃）：{last_error}") from exc
    raise RuntimeError(last_error)
