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
    return (
        "Natural ambient sound matching the scene: soft environmental room tone, gentle movement foley "
        "and subtle atmospheric air, synchronized with the visible action."
    )


def _motion_sentence(camera_motion: str) -> str:
    return MOTION_SENTENCES.get((camera_motion or "static").strip(), "The camera moves smoothly with cinematic grace.")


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
    subj = _subject_sentence(characters_en)
    if subj:
        desc_parts.append(subj)
    setting = _setting_sentence(scene_en)
    if setting:
        desc_parts.append(setting)
    desc_parts.append(_motion_sentence(camera_motion))
    lines.append("integrated_multimodal_description: " + " ".join(p for p in desc_parts if p))
    lines.append("overall_soundscape: " + _soundscape_text(scene_en))
    lines.append("non_diegetic_music: N/A")
    return "\n".join(lines)


def _build_ref2va_prompt(
    *, visual_en: str, characters_en: list[str], scene_en: str,
    shot_size: str, camera_angle: str, camera_motion: str, refs_vision: list[dict] | None,
) -> str:
    # Reference images passed to Ref2VA are the "reference" role entries (may be placeholders without vision captions yet)
    refs = [r for r in (refs_vision or []) if r.get("role") == "reference"]
    if not refs:
        refs = [r for r in (refs_vision or []) if r.get("description_en") or r.get("summary")]
    refs = refs[:3]
    n_refs = len(refs)
    chars = [_clean(c).rstrip(".") for c in (characters_en or []) if _clean(c)][:4]

    def _overlap(a: str, b: str) -> bool:
        al, bl = _clean(a).lower(), _clean(b).lower()
        if not al or not bl:
            return False
        if al in bl or bl in al:
            return True
        stop = {"the", "and", "with", "from", "that", "this", "into", "onto", "her", "his", "its", "are", "wearing", "wears", "worn"}
        wa = {w for w in re.findall(r"[a-z]+", al) if len(w) > 2 and w not in stop}
        wb = {w for w in re.findall(r"[a-z]+", bl) if len(w) > 2 and w not in stop}
        if not wa or not wb:
            return False
        return len(wa & wb) >= max(2, round(min(len(wa), len(wb)) * 0.3))

    subjects: list[dict] = [{"text": ch, "pics": [], "generic": False} for ch in chars]
    used_refs: set[int] = set()
    unmatched_refs: list[int] = []
    # 1) Match reference-image vision subjects to characters by description overlap (never by blind index).
    for ri, r in enumerate(refs, 1):
        subs = [_clean(s).rstrip(".") for s in (r.get("subjects") or []) if _clean(s)]
        if not subs:
            continue
        matched = next((s for s in subjects if any(_overlap(sub, s["text"]) for sub in subs)), None)
        if matched is not None:
            matched["pics"].append(ri)
            used_refs.add(ri)
        else:
            unmatched_refs.append(ri)
    # 2) Reference images without vision subjects: bind positionally only when counts clearly line up
    #    (e.g. one character card per reference image before any image was analyzed).
    unbound_chars = [s for s in subjects if not s["pics"]]
    plain_refs = [
        ri for ri in range(1, n_refs + 1)
        if ri not in used_refs and not [x for x in (refs[ri - 1].get("subjects") or []) if _clean(x)]
    ]
    if unbound_chars and plain_refs and len(unbound_chars) == len(plain_refs):
        for s, ri in zip(unbound_chars, plain_refs, strict=False):
            s["pics"].append(ri)
            used_refs.add(ri)
    # 3) Reference images that describe subjects not covered by any character card -> new subjects citing them.
    for ri in unmatched_refs:
        if ri in used_refs:
            continue
        subs = [_clean(s).rstrip(".") for s in (refs[ri - 1].get("subjects") or []) if _clean(s)]
        subjects.append({"text": "; ".join(subs[:2]), "pics": [ri], "generic": False})
        used_refs.add(ri)

    scene_desc = _clean(scene_en).rstrip(".")
    if not scene_desc:
        scene_desc = next((_clean(r.get("scene")).rstrip(".") for r in refs if _clean(r.get("scene"))), "")
    scene_label = ""
    scene_ref: int | None = None
    if scene_desc:
        scene_ref = next((ri for ri in range(1, n_refs + 1) if ri not in used_refs), None)
        if scene_ref:
            used_refs.add(scene_ref)

    # Remaining reference images (no vision subjects, not used for the scene) -> generic visual-content subject.
    # Official ref guide: every image that only defines content is cited inside a definition instead of a
    # standalone <Picture N> entry.
    for ri, r in enumerate(refs, 1):
        if ri in used_refs:
            continue
        desc = _compact(r.get("description_en") or r.get("summary") or "", 60).rstrip(".")
        subjects.append({"text": desc, "pics": [ri], "generic": True})
        used_refs.add(ri)

    subject_lines: list[str] = []
    subject_labels: list[str] = []
    cast_labels: list[str] = []
    for idx, s in enumerate(subjects, 1):
        label = f"<Subject {idx}>"
        subject_labels.append(label)
        pics = sorted(set(s["pics"]))
        cite = (" shown in " + ", ".join(f"<Picture {p}>" for p in pics)) if pics else ""
        if s["generic"]:
            if s["text"]:
                subject_lines.append(f"{label} is the visual content and style shown in <Picture {pics[0]}>: {s['text']}.")
            else:
                subject_lines.append(f"{label} is the visual content and style shown in <Picture {pics[0]}>.")
        else:
            cast_labels.append(label)
            if cite:
                subject_lines.append(f"{label} is the character{cite}: {s['text']}.")
            else:
                subject_lines.append(f"{label} is a main character: {s['text']}.")
    if scene_desc:
        cite = f" shown in <Picture {scene_ref}>" if scene_ref else ""
        subject_lines.append(f"<Scene 1> is the setting{cite}: {scene_desc}.")
        scene_label = "<Scene 1>"

    if not subject_lines:
        subject_lines.append("<Subject 1> is the main subject described in the shot.")
        subject_labels.append("<Subject 1>")
        cast_labels.append("<Subject 1>")

    summary_src = _leading_sentences(visual_en, 2) or _leading_sentences(
        next((r.get("summary") for r in refs if r.get("summary")), ""), 1
    ) or "A cinematic moment driven by the reference images"
    summary_text = f"[reference generation] {_sentence(summary_src)}"

    retention: list[str] = []
    for lbl in subject_labels:
        retention.append(
            f"{lbl} (appears in [Shot 1]): fully_preserved - face, identity, hair, clothing and key visual features stay consistent with the reference."
        )
    if scene_label:
        retention.append(
            f"{scene_label} (appears in [Shot 1]): fully_preserved - location, lighting and atmosphere stay consistent with the reference."
        )
    for ri in range(1, n_refs + 1):
        retention.append(
            f"<Picture {ri}> ([Shot 1] reference image): fully_preserved - visual style, colors, composition and details of the reference image are preserved."
        )

    style_sentences = [
        "The target video uses a cinematic photorealistic style with natural lighting, shallow depth of field and refined film-grade color grading."
    ]
    vstyle = next((_clean(r.get("style")).rstrip(".") for r in refs if _clean(r.get("style"))), "")
    if not vstyle:
        vstyle = next((_clean(r.get("lighting")).rstrip(".") for r in refs if _clean(r.get("lighting"))), "")
    if vstyle:
        style_sentences.append(f"The visual look follows the reference: {vstyle}.")

    body_parts = [f"[Shot 1] {_size_angle(shot_size, camera_angle)}."]
    if visual_en:
        body_parts.append(_sentence(visual_en))
    if subject_labels:
        featured = cast_labels or subject_labels
        body_parts.append(f"The shot features {', '.join(featured)}.")
    if scene_label:
        body_parts.append(f"Setting: {scene_label}.")
    body_parts.append(_motion_sentence(camera_motion))
    for ri, r in enumerate(refs, 1):
        desc = _compact(r.get("description_en") or r.get("summary") or "", 90).rstrip(".")
        if desc:
            body_parts.append(f"<Picture {ri}> shows {desc}.")
        body_parts.append(f"Keep the appearance, styling and visual details of <Picture {ri}> consistent throughout the shot.")
    detailed = " ".join(style_sentences) + " " + " ".join(p for p in body_parts if p)

    lines = ["subject_definitions:", *subject_lines, "", "summary:", summary_text, "", "retention_analysis:", *retention,
             "", "detailed_description:", detailed, "", "overall_soundscape: " + _soundscape_text(scene_en),
             "", "non_diegetic_music: N/A"]
    return "\n".join(lines)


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
        return _build_ref2va_prompt(
            visual_en=visual, characters_en=chars, scene_en=scene,
            shot_size=shot_size, camera_angle=camera_angle, camera_motion=camera_motion, refs_vision=refs_vision,
        )
    ff_entry = _frame_entries(refs_vision, "first_frame")
    lf_entry = _frame_entries(refs_vision, "last_frame")
    first_cap = _frame_caption(ff_entry, first_frame_en)
    last_cap = _frame_caption(lf_entry, last_frame_en)
    if not visual:
        visual = first_cap or last_cap or (
            _compact(refs_vision[0].get("description_en") or "", 60).rstrip(".") if refs_vision else ""
        )
    return _build_base_prompt(
        variant, visual_en=visual, characters_en=chars, scene_en=scene,
        shot_size=shot_size, camera_angle=camera_angle, camera_motion=camera_motion,
        duration_s=duration_s, first_cap=first_cap, last_cap=last_cap,
    )
