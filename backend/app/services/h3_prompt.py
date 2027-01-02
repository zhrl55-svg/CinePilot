"""Official MiniMax-H3 prompt templates (English only), shared by tela submit and the model adapter.

Base generation modes (T2VA / I2VA / FL2VA / L2VA) use the three-field structure:

    [alignment instruction line for image-conditioned modes + one blank line]
    integrated_multimodal_description: [Shot 1] ...
    overall_soundscape: ...
    non_diegetic_music: ...

Reference generation (Ref2VA) uses the six-section structure:

    subject_definitions: / summary: / retention_analysis: / detailed_description: /
    overall_soundscape: / non_diegetic_music:

Aligned with MiniMaxAI/MiniMax-H3 docs:
- VIDEO_PROMPT_WRITING_GUIDE_base_en.md (T2VA / I2VA / FL2VA / L2VA)
- VIDEO_PROMPT_WRITING_GUIDE_ref_en.md  (Ref2VA)
"""
from __future__ import annotations

import re
from typing import Any


_CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")

SIZE_PHRASES = {
    "extreme_wide": "extreme wide establishing shot",
    "wide": "wide shot",
    "medium": "medium shot",
    "close_up": "close-up shot",
    "extreme_close_up": "extreme close-up shot",
    "custom": "custom framing shot",
}

ANGLE_PHRASES = {
    "eye_level": "at eye level",
    "low_angle": "from a low angle looking up at the subject",
    "high_angle": "from a high angle looking down at the subject",
    "overhead": "from a top-down overhead angle",
    "dutch": "with a slightly tilted Dutch angle",
    "over_shoulder": "over the shoulder of the foreground character",
    "pov": "from a first-person point-of-view angle",
    "worm_eye": "from an extreme low worm's-eye angle looking straight up",
    "profile": "from a side profile angle",
    "three_quarter": "from a three-quarter angle",
    "custom": "at a cinematic camera angle",
}

# Natural-English camera motion: movement type + amplitude + speed (official H3 style)
MOTION_SENTENCES = {
    "static": "The camera remains locked off in a static frame with subtle atmospheric motion.",
    "pan": "The camera pans horizontally with moderate amplitude at slow speed, smoothly scanning the scene.",
    "tilt": "The camera tilts vertically with small amplitude at slow speed, revealing the scene from bottom to top.",
    "dolly_in": "The camera pushes in with small amplitude at slow speed toward the subject.",
    "dolly_out": "The camera pulls back with small amplitude at slow speed away from the subject.",
    "tracking": "The camera tracks alongside the subject with moderate amplitude at steady speed, following the movement.",
    "handheld": "The camera moves handheld with subtle natural shake at gentle speed, breathing with the scene.",
    "arc": "The camera arcs around the subject with moderate amplitude at slow speed, orbiting smoothly.",
    "crane_up": "The camera cranes upward with moderate amplitude at slow speed, rising to reveal the wider scene.",
    "crane_down": "The camera cranes downward with moderate amplitude at slow speed, descending toward the subject.",
    "whip_pan": "The camera whip-pans quickly with large amplitude and settles onto the subject.",
    "steadicam": "The camera glides on a steadicam with moderate amplitude at steady speed through the space.",
}


def _clean(text: Any) -> str:
    if not isinstance(text, str):
        return ""
    text = _CJK_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def _sentence(text: str) -> str:
    t = _clean(text).strip(" ,;")
    if not t:
        return ""
    return t if t[-1] in ".!?" else t + "."


def _leading_sentences(text: str, n: int = 2) -> str:
    t = _clean(text)
    if not t:
        return ""
    parts = [p for p in re.split(r"(?<=[.!?])\s+", t) if p.strip()]
    return " ".join(parts[:n]).strip()


def _compact(text: str, max_words: int) -> str:
    t = _clean(text)
    words = t.split()
    if len(words) <= max_words:
        return t
    return " ".join(words[:max_words]).rstrip(",;") + "."


def effective_h3_mode(mode: str | None, has_first: bool, has_last: bool) -> str:
    """Resolve the concrete H3 task variant: t2va | i2va | fl2va | l2va | ref2va."""
    m = (mode or "t2va").strip().lower()
    if m == "ref2va":
        return "ref2va"
    if has_first and has_last:
        return "fl2va"
    if has_first:
        return "i2va"
    if has_last:
        return "l2va"
    return "t2va"


def _subject_sentence(characters_en: list[str]) -> str:
    chars = [_clean(c).rstrip(".") for c in (characters_en or []) if _clean(c)]
    if not chars:
        return ""
    if len(chars) == 1:
        return f"The main subject is {chars[0]}."
    return "The main subjects are " + "; ".join(chars) + "."


def _setting_sentence(scene_en: str) -> str:
    s = _clean(scene_en).rstrip(".")
    return f"The scene is set in {s}." if s else ""


def _soundscape_text(scene_en: str) -> str:
    """1-2 sentence ambient/action soundscape derived from scene keywords (official: 1-4 sentences, no dialogue)."""
    text = (scene_en or "").lower()
    cues: list[str] = []
    if re.search(r"\b(rain|rainfall|drizzle|storm|rainy)\b", text):
        cues.append("steady rain falling outside")
    if re.search(r"\b(fire|firelight|campfire|flame|flames|ember|embers)\b", text):
        cues.append("soft crackling of a low fire")
    if re.search(r"\b(river|stream|water|sea|waves?|lake|waterfall)\b", text):
        cues.append("gentle water sounds")
    if re.search(r"\b(wind|grass|grassland|leaves|trees?)\b", text):
        cues.append("light wind moving through the air")
    if not cues and re.search(r"\b(indoor|cave|room|interior|shop|cafe|café|hall)\b", text):
        cues.append("quiet interior room tone")
    if cues:
        return (
            "Natural ambient sound matching the scene: " + ", ".join(cues[:4])
            + ", with subtle movement foley synchronized to the visible action."
        )
    return (
        "Natural ambient sound matching the scene: soft environmental room tone, gentle movement foley "
        "and subtle atmospheric air, synchronized with the visible action."
    )


def _motion_sentence(camera_motion: str) -> str:
    return MOTION_SENTENCES.get((camera_motion or "static").strip(), "The camera moves smoothly with cinematic grace.")


def _conditioned_motion(visual: str, camera_motion: str) -> str:
    # The generated motion may describe a timed camera transition. Avoid adding a
    # conflicting default (especially a locked-off camera) after it.
    if re.search(r"\b(camera|dolly|steadicam|handheld|tracking shot|whip-pan)\b", visual, re.I):
        return ""
    return _motion_sentence(camera_motion)


def _size_angle(shot_size: str, camera_angle: str) -> str:
    size_phrase = SIZE_PHRASES.get((shot_size or "medium").strip(), f"{_clean(shot_size) or 'medium'} shot")
    angle_phrase = ANGLE_PHRASES.get((camera_angle or "eye_level").strip(), "at a cinematic camera angle")
    return f"{size_phrase}, {angle_phrase}"


def _frame_entries(refs_vision: list[dict] | None, role: str) -> dict | None:
    for r in refs_vision or []:
        if r.get("role") == role and (r.get("description_en") or r.get("summary")):
            return r
    return None


def _frame_caption(entry: dict | None, fallback: str) -> str:
    cap = _leading_sentences(fallback, 2) if fallback else ""
    if not cap and entry:
        cap = _leading_sentences(entry.get("description_en") or entry.get("summary") or "", 2)
    return cap.rstrip(".")


def _base_frame_sentence(variant: str, first_cap: str, last_cap: str) -> str:
    # Base-mode body text refers to input pictures in plain English ("Picture 1"); only the alignment
    # instruction line uses the exact bracketed syntax from the official guide.
    if variant == "i2va":
        where = f", where {first_cap}" if first_cap else ""
        return (
            f"The shot begins exactly on Picture 1{where}, matching its appearance, clothing, pose and environment, "
            "and the action develops naturally from that exact frame."
        )
    if variant == "fl2va":
        where1 = f", where {first_cap}" if first_cap else ""
        where2 = f", where {last_cap}" if last_cap else ""
        return (
            f"The shot begins exactly on Picture 1{where1}, develops through smooth continuous action, "
            f"and ends exactly on Picture 2{where2}, matching the final composition and lighting."
        )
    if variant == "l2va":
        where = f", where {last_cap}" if last_cap else ""
        return (
            f"The action develops smoothly toward the ending and finishes exactly on Picture 1{where}, "
            "matching its composition, pose and lighting."
        )
    return ""


def _alignment_line(variant: str, duration_s: float) -> str:
    end = f"{max(0.0, float(duration_s)):.2f}"
    if variant == "i2va":
        return "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced."
    if variant == "fl2va":
        return (
            "How the reference pictures align with the target video — Picture 1 (from Shot 1) aligns with the "
            f"0.00-second mark of the target video; Picture 2 (from Shot 1) aligns with the {end}-second mark of the target video."
        )
    if variant == "l2va":
        return (
            "How the reference pictures align with the target video — <Picture 1> (from [Shot 1]) aligns with "
            f"the {end}-second mark of the target video."
        )
    return ""


def _build_base_prompt(
    variant: str, *, visual_en: str, characters_en: list[str], scene_en: str,
    shot_size: str, camera_angle: str, camera_motion: str,
    duration_s: float, first_cap: str, last_cap: str,
) -> str:
    lines: list[str] = []
    alignment = _alignment_line(variant, duration_s)
    if alignment:
        lines += [alignment, ""]
    desc_parts = [f"[Shot 1] Live-action, cinematic, {_size_angle(shot_size, camera_angle)}."]
    if visual_en:
        desc_parts.append(_sentence(visual_en))
    frame_sentence = _base_frame_sentence(variant, first_cap, last_cap)
    if frame_sentence:
        desc_parts.append(frame_sentence)
    if variant == "t2va":
        subj = _subject_sentence(characters_en)
        if subj:
            desc_parts.append(subj)
        setting = _setting_sentence(scene_en)
        if setting:
            desc_parts.append(setting)
    else:
        desc_parts.append("Preserve the visual identity and setting from the supplied keyframe images.")
    motion = _motion_sentence(camera_motion) if variant == "t2va" else _conditioned_motion(visual_en, camera_motion)
    if motion:
        desc_parts.append(motion)
    lines.append("integrated_multimodal_description: " + " ".join(p for p in desc_parts if p))
    lines.append("overall_soundscape: " + _soundscape_text(scene_en if variant == "t2va" else ""))
    lines.append("non_diegetic_music: N/A")
    return "\n".join(lines)


def _reference_motion_prompt(visual: str, shot_size: str, camera_angle: str, camera_motion: str, count: int) -> str:
    """Bind pictures without restating their visual contents."""
    count = max(1, min(3, count))
    definitions = [f"<Subject {i}> is the visual content supplied by <Picture {i}>." for i in range(1, count + 1)]
    retention = [
        f"<Picture {i}> ([Shot 1] reference image): preserve the identity, setting and visual details shown in the image."
        for i in range(1, count + 1)
    ]
    details = [f"[Shot 1] {_size_angle(shot_size, camera_angle)}."]
    if visual:
        details.append(_sentence(visual))
    motion = _conditioned_motion(visual, camera_motion)
    if motion:
        details.append(motion)
    details.append("Keep lighting continuous, changing it only when motivated by the action or camera movement.")
    return "\n".join([
        "subject_definitions:", *definitions, "", "summary:",
        "[reference generation] A continuous shot using the supplied visual references.",
        "", "retention_analysis:", *retention, "", "detailed_description:", " ".join(details),
        "", "overall_soundscape: Natural ambient sound with subtle foley synchronized to the visible action.",
        "", "non_diegetic_music: N/A",
    ])


def build_h3_prompt(
    *,
    visual_en: str = "",
    characters_en: list[str] | None = None,
    scene_en: str = "",
    shot_size: str = "medium",
    camera_angle: str = "eye_level",
    camera_motion: str = "static",
    mode: str = "t2va",
    has_first: bool = False,
    has_last: bool = False,
    duration_s: float = 3.0,
    refs_vision: list[dict] | None = None,
    first_frame_en: str = "",
    last_frame_en: str = "",
) -> str:
    """Build the official MiniMax-H3 prompt for the resolved task variant (English only)."""
    visual = _clean(visual_en)
    chars = [_clean(c) for c in (characters_en or []) if _clean(c)]
    scene = _clean(scene_en)
    variant = effective_h3_mode(mode, has_first, has_last)
    if variant == "ref2va":
        refs = [r for r in (refs_vision or []) if r.get("role") == "reference"]
        return _reference_motion_prompt(visual, shot_size, camera_angle, camera_motion, len(refs))
    ff_entry = _frame_entries(refs_vision, "first_frame")
    lf_entry = _frame_entries(refs_vision, "last_frame")
    first_cap = _frame_caption(ff_entry, first_frame_en) if variant == "t2va" else ""
    last_cap = _frame_caption(lf_entry, last_frame_en) if variant == "t2va" else ""
    if not visual and variant == "t2va":
        visual = first_cap or last_cap or (
            _compact(refs_vision[0].get("description_en") or "", 60).rstrip(".") if refs_vision else ""
        )
    return _build_base_prompt(
        variant, visual_en=visual, characters_en=chars, scene_en=scene,
        shot_size=shot_size, camera_angle=camera_angle, camera_motion=camera_motion,
        duration_s=duration_s, first_cap=first_cap, last_cap=last_cap,
    )
