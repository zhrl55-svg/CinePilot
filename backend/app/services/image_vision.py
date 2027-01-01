"""Vision-based description of shot reference / keyframe images.

Uses the configured OpenAI-compatible LLM gateway with a multimodal `image_url` (base64 data URI)
message. Results are cached in `ShotReferenceImage.vision_json` and injected into character / scene
cards and compiled prompts so prompts follow what is actually visible in the images.
"""
from __future__ import annotations

import base64
import json
import re
import threading
from pathlib import Path
from typing import Any

MAX_VISION_BYTES = 8 * 1024 * 1024
_CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_FIELDS = ("summary", "scene", "lighting", "camera", "action", "style", "text_in_image")
_ROLE_HINTS = {
    "first_frame": "first frame of the shot (exact opening frame for image-to-video)",
    "last_frame": "last frame of the shot (exact ending frame for image-to-video)",
    "reference": "reference image for the character, object, scene or visual style",
}

_STUDIO_SCENE_RE = re.compile(
    r"(studio|backdrop|seamless|solid black background|plain beige|isolated studio|product photo|"
    r"figurine rests|cyclorama|plain background|uniform matte background|studio void|mockup|display base)",
    re.I,
)


def looks_like_studio_scene(text: str | None) -> bool:
    """True for product / character-sheet photo backdrops (studio void, seamless paper, etc.).

    Such descriptions come from figurine or reference-sheet photos and must not leak into the scene setting.
    """
    return bool(text and _STUDIO_SCENE_RE.search(text))


VISION_SYSTEM = """You are a film cinematographer and visual analyst. Describe the provided reference image precisely in English for use in AI video-generation prompts.
Return ONE strict JSON object with exactly these keys:
{
  "summary": "1-2 English sentences describing the whole image (who/what is visible, what is happening, overall composition)",
  "subjects": ["English description of each visible person/animal/object: apparent age and gender presentation, hair, face, expression, pose, wardrobe, accessories"],
  "scene": "English description of the environment, setting, location and background",
  "lighting": "English description of lighting, time of day, color palette and atmosphere",
  "camera": "English description of shot size, camera angle, lens/depth of field and composition",
  "action": "English description of the visible action, gesture or pose and emotional mood",
  "style": "English description of visual style and medium (photo, anime, 3D, painting), texture and color grading",
  "text_in_image": "verbatim visible text in English double quotes, or empty string"
}
Rules:
- Write ALL values in English only; never output Chinese.
- Be concrete and visual (colors, materials, clothing, facial features). No storytelling or speculation.
- Keep each string under 220 characters; subjects array has at most 4 items (empty array if nothing stands out)."""


class VisionUnavailable(Exception):
    """Vision LLM is not configured or cannot accept images."""


# One in-flight vision analysis per shot: avoids duplicate (slow) LLM calls when several requests
# (explicit analyze, compiled-prompt, tela submit) notice the same not-yet-described image at once.
_SHOT_LOCKS: dict[str, threading.Lock] = {}
_SHOT_LOCKS_GUARD = threading.Lock()


def shot_analysis_lock(shot_id: str) -> threading.Lock:
    with _SHOT_LOCKS_GUARD:
        lock = _SHOT_LOCKS.get(shot_id)
        if lock is None:
            lock = threading.Lock()
            _SHOT_LOCKS[shot_id] = lock
        return lock


def _source_stamp(path: Path) -> str:
    try:
        st = path.stat()
        return f"{st.st_size}:{int(st.st_mtime)}"
    except OSError:
        return ""


def _clean_str(v: Any, limit: int = 600) -> str:
    if not isinstance(v, str):
        return ""
    v = _CJK_RE.sub(" ", v)
    v = re.sub(r"\s+", " ", v).strip(" ,;")
    return v[:limit]


def _effective_timeout() -> float | None:
    try:
        from app.adapters.llm import get_effective_llm_settings
        t = float(get_effective_llm_settings().get("timeout_s") or 0)
        return min(t, 120.0) if t > 0 else None
    except Exception:
        return None


def _default_provider():
    from app.adapters.llm import LLMConfigError, get_effective_llm_settings, get_llm_provider

    eff = get_effective_llm_settings()
    if str(eff.get("provider") or "mock").lower() != "openai_compatible":
        raise VisionUnavailable("未配置 OpenAI 兼容的大语言模型网关，无法识别图片描述（请在「LLM 设置」中配置支持视觉的网关）")
    try:
        prov = get_llm_provider("openai_compatible")
    except LLMConfigError as exc:
        raise VisionUnavailable(str(exc)) from exc
    if not hasattr(prov, "complete_vision"):
        raise VisionUnavailable("当前 LLM Provider 不支持视觉（图片）输入")
    return prov


def vision_available() -> tuple[bool, str]:
    try:
        _default_provider()
        return True, ""
    except VisionUnavailable as exc:
        return False, str(exc)
    except Exception as exc:  # defensive: never break the caller
        return False, f"{type(exc).__name__}"


def parse_vision_reply(text: str) -> dict:
    raw = (text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.I)
    raw = re.sub(r"\s*```$", "", raw)
    obj: Any = None
    try:
        obj = json.loads(raw)
    except Exception:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
            except Exception:
                obj = None
    if not isinstance(obj, dict):
        raise ValueError("视觉模型返回的内容不是 JSON 对象")
    out: dict[str, Any] = {k: _clean_str(obj.get(k)) for k in _FIELDS}
    subs = obj.get("subjects")
    if isinstance(subs, str):
        subs = [subs]
    if not isinstance(subs, list):
        subs = []
    out["subjects"] = [s for s in (_clean_str(x, 400) for x in subs) if s][:4]
    if not out["summary"]:
        out["summary"] = _clean_str(" ".join(x for x in [*out["subjects"][:1], out["scene"], out["lighting"]] if x))
    if not out["summary"] and not out["subjects"] and not out["scene"]:
        raise ValueError("视觉模型没有返回有效的图片描述")
    return out


def normalize_vision(obj: Any, stamp: str = "") -> dict | None:
    if not isinstance(obj, dict):
        return None
    out: dict[str, Any] = {k: _clean_str(obj.get(k)) for k in _FIELDS}
    subs = obj.get("subjects")
    if not isinstance(subs, list):
        subs = []
    out["subjects"] = [s for s in (_clean_str(x, 400) for x in subs) if s][:4]
    if stamp:
        out["source_stamp"] = stamp
    elif obj.get("source_stamp"):
        out["source_stamp"] = str(obj.get("source_stamp"))
    if obj.get("role"):
        out["role"] = str(obj.get("role"))
    if not out["summary"] and not out["subjects"] and not out["scene"]:
        return None
    return out


def parse_stored_vision(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        return normalize_vision(json.loads(raw))
    except Exception:
        return None


def load_vision(ref: Any) -> dict | None:
    return parse_stored_vision(getattr(ref, "vision_json", None))


def vision_summary_text(ref: Any) -> str:
    v = load_vision(ref)
    if not v:
        return ""
    return (v.get("summary") or "").strip()


def vision_is_fresh(ref: Any) -> bool:
    v = load_vision(ref)
    if not v:
        return False
    stamp = _source_stamp(Path(getattr(ref, "stored_path", "") or ""))
    return bool(stamp) and v.get("source_stamp") == stamp


def vision_description_en(v: dict | None) -> str:
    """Prompt-friendly English paragraph built from a stored vision description (CJK-free).

    Studio / seamless photo backdrops of character-sheet images are omitted so product-photo backgrounds
    never leak into scene or action descriptions.
    """
    if not isinstance(v, dict):
        return ""
    parts: list[str] = []
    scene_raw = v.get("scene") or ""
    lighting_raw = v.get("lighting") or ""
    studio = looks_like_studio_scene(_clean_str(scene_raw, 500)) or looks_like_studio_scene(_clean_str(lighting_raw, 400))
    summary = _clean_str(v.get("summary") or "", 600)
    if summary and not (studio and looks_like_studio_scene(summary)):
        parts.append(summary.rstrip(".") + ".")
    subs = [_clean_str(s, 400) for s in (v.get("subjects") or []) if _clean_str(s, 400)]
    if subs:
        parts.append("Visible subjects: " + "; ".join(subs[:4]).rstrip(".") + ".")
    scene = _clean_str(scene_raw, 500)
    if scene and not looks_like_studio_scene(scene):
        parts.append("Setting: " + scene.rstrip(".") + ".")
    lighting = _clean_str(lighting_raw, 400)
    if lighting and not studio and not looks_like_studio_scene(lighting):
        parts.append("Lighting: " + lighting.rstrip(".") + ".")
    camera = _clean_str(v.get("camera") or "", 300)
    if camera:
        parts.append("Camera and composition: " + camera.rstrip(".") + ".")
    action = _clean_str(v.get("action") or "", 400)
    if action:
        parts.append("Visible action: " + action.rstrip(".") + ".")
    style = _clean_str(v.get("style") or "", 300)
    if style:
        parts.append("Visual style: " + style.rstrip(".") + ".")
    return " ".join(parts).strip()


def describe_image_file(path: Path | str, *, role: str = "reference", context: str = "", provider: Any = None, timeout_s: float | None = None) -> dict:
    """Call the vision LLM on one image file and return the normalized description dict (raises on failure)."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"图片文件不存在：{p}")
    data = p.read_bytes()
    if not data:
        raise ValueError("图片内容为空")
    if len(data) > MAX_VISION_BYTES:
        raise ValueError(f"图片超过 {MAX_VISION_BYTES // (1024 * 1024)}MB，无法自动识别描述")
    from app.services.shot_refs import sniff_image_mime

    mime = sniff_image_mime(data) or "image/png"
    data_url = f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
    prov = provider if provider is not None else _default_provider()
    role_hint = _ROLE_HINTS.get(role, _ROLE_HINTS["reference"])
    ctx = (context or "").strip()[:600]
    user_text = (
        f"This image is the {role_hint}.\n"
        + (f"Shot intent (for context only, do not translate it): {ctx}\n" if ctx else "")
        + "Describe only what is actually visible in the image. Return the JSON object."
    )
    raw = prov.complete_vision(VISION_SYSTEM, user_text, data_url, timeout_s=timeout_s or _effective_timeout())
    parsed = parse_vision_reply(raw)
    parsed["source_stamp"] = _source_stamp(p)
    parsed["role"] = role
    return parsed


def ensure_refs_described(db: Any, shot: Any, *, limit: int = 5, force: bool = False) -> tuple[int, str]:
    """Best-effort: vision-describe the shot's reference images lacking a fresh caption (never raises).

    Priority: first frame -> last frame -> reference images in order. Returns (analyzed_count, error).
    If another request is already analyzing this shot, skip immediately instead of waiting (the caller
    still gets whatever captions are already cached; the running analysis notifies the UI when done).
    """
    available, reason = vision_available()
    if not available:
        return 0, reason
    from app.services.shot_refs import list_shot_refs

    lock = shot_analysis_lock(shot.id)
    if not lock.acquire(blocking=False):
        return 0, "正在识别图片描述"
    try:
        refs = list_shot_refs(db, shot.id)
        for r in refs:
            try:
                db.refresh(r)  # pick up captions committed by a just-finished analysis in another session
            except Exception:
                pass
        order = {"first_frame": 0, "last_frame": 1}
        refs.sort(key=lambda r: (order.get(r.role, 2), r.order_index or 0))
        targets = [r for r in refs if force or not vision_is_fresh(r)][: max(0, limit)]
        analyzed = 0
        last_err = ""
        for r in targets:
            status, err = analyze_ref(db, r, force=force)
            if status == "analyzed":
                analyzed += 1
            elif status == "unavailable":
                return analyzed, err or reason
            elif err:
                last_err = err
        if analyzed or any(load_vision(r) for r in list_shot_refs(db, shot.id)):
            try:
                apply_vision_to_cards(db, shot, refs=list_shot_refs(db, shot.id))
                db.commit()
            except Exception:
                db.rollback()
        return analyzed, last_err
    finally:
        lock.release()


def analyze_ref(db: Any, ref: Any, *, force: bool = False, provider: Any = None) -> tuple[str, str]:
    """Analyze one reference image and persist vision_json. Returns (status, error).

    status: "analyzed" | "skipped" (fresh cache) | "unavailable" | "failed".
    """
    if not force and vision_is_fresh(ref):
        return "skipped", ""
    from app.db.models import Shot

    shot = db.get(Shot, ref.shot_id) if getattr(ref, "shot_id", None) else None
    context = ""
    if shot is not None:
        context = f"{shot.action or ''} {shot.director_notes or ''}".strip()
    try:
        vision = describe_image_file(ref.stored_path, role=ref.role, context=context, provider=provider)
    except VisionUnavailable as exc:
        return "unavailable", str(exc)
    except Exception as exc:
        return "failed", str(exc)[:300]
    ref.vision_json = json.dumps(vision, ensure_ascii=False)
    # Do NOT flush/commit here: the caller commits once after the whole batch. Flushing per image would
    # open a SQLite write transaction that stays open across the remaining (slow) vision LLM calls and
    # block other writes such as uploading another reference image.
    return "analyzed", ""


def _auto_en_sync(cur: dict | None, text: str) -> tuple[dict | None, bool]:
    """Set/update `en` only when blank or still the previously auto-filled value (tracked in `en_auto`).

    Manually written English text (no matching `en_auto` marker) is never overwritten.
    Returns (new_dict_or_None, changed).
    """
    cur = dict(cur or {})
    en = cur.get("en") if isinstance(cur.get("en"), str) else ""
    auto = cur.get("en_auto") if isinstance(cur.get("en_auto"), str) else ""
    text = (text or "").strip()
    if not text:
        if auto and en.strip() and en.strip() == auto.strip():
            cur.pop("en", None)
            cur.pop("en_auto", None)
            return cur, True
        return None, False
    if not en.strip():
        cur["en"] = text
        cur["en_auto"] = text
        return cur, True
    if auto and en.strip() == auto.strip() and en.strip() != text:
        cur["en"] = text
        cur["en_auto"] = text
        return cur, True
    return None, False


def clear_auto_cards(db: Any, shot: Any) -> bool:
    """Remove English card fields that were auto-filled from vision (still equal to their `en_auto` marker)."""
    if shot is None:
        return False
    changed = False
    targets: list[tuple[Any, tuple[str, ...]]] = [(c, ("appearance", "wardrobe")) for c in list(shot.characters or [])]
    if shot.scene is not None:
        targets.append((shot.scene, ("environment", "lighting")))
    for obj, attrs in targets:
        for attr in attrs:
            cur = getattr(obj, attr) or {}
            if not isinstance(cur, dict):
                continue
            en = cur.get("en") if isinstance(cur.get("en"), str) else ""
            auto = cur.get("en_auto") if isinstance(cur.get("en_auto"), str) else ""
            if auto and en.strip() and en.strip() == auto.strip():
                setattr(obj, attr, {k: v for k, v in cur.items() if k not in ("en", "en_auto")})
                db.add(obj)
                changed = True
    return changed


def apply_vision_to_cards(db: Any, shot: Any, *, refs: list | None = None) -> bool:
    """Fill/refresh English character & scene card fields from the shot's analyzed reference images.

    Blank fields are filled; fields auto-filled by an earlier vision run (tracked via `en_auto`) are
    refreshed when the images change. Manually written English text is never overwritten.
    """
    if shot is None:
        return False
    from app.services.shot_refs import list_shot_refs

    if refs is None:
        refs = list_shot_refs(db, shot.id)
    order = {"first_frame": 0, "last_frame": 1}
    ordered = sorted(refs, key=lambda r: (order.get(r.role, 2), r.order_index or 0))
    visions = [v for v in (load_vision(r) for r in ordered) if v]
    if not visions:
        return False
    subjects: list[str] = []
    for v in visions:
        for s in v.get("subjects") or []:
            s = _clean_str(s, 400)
            if s and s not in subjects:
                subjects.append(s)

    def _pick(key: str, limit: int) -> str:
        for v in visions:
            # Skip whole entries whose background is a studio / seamless photo backdrop (character sheets, figurines)
            if looks_like_studio_scene(_clean_str(v.get("scene"), 500)):
                continue
            txt = _clean_str(v.get(key), limit)
            if txt and not looks_like_studio_scene(txt):
                return txt
        return ""

    scene_text = _pick("scene", 500)
    lighting_text = _pick("lighting", 400)
    summary = next((_clean_str(v.get("summary"), 600) for v in visions if _clean_str(v.get("summary"), 600)), "")

    changed = False
    chars = list(shot.characters or [])
    for i, c in enumerate(chars):
        desc = c.description or ""
        if desc and not _CJK_RE.search(desc) and len(desc.strip()) >= 12:
            continue
        if len(chars) == 1:
            text = "; ".join(subjects[:3]) if subjects else summary
        else:
            text = subjects[i] if i < len(subjects) else ""
        nxt, ch = _auto_en_sync(c.appearance, text)
        if ch:
            c.appearance = nxt or {}
            db.add(c)
            changed = True
    scene = shot.scene
    if scene is not None:
        env_fallback = summary if summary and not looks_like_studio_scene(summary) else ""
        nxt, ch = _auto_en_sync(scene.environment, scene_text or env_fallback)
        if ch:
            scene.environment = nxt or {}
            db.add(scene)
            changed = True
        nxt, ch = _auto_en_sync(scene.lighting, lighting_text)
        if ch:
            scene.lighting = nxt or {}
            db.add(scene)
            changed = True
    return changed


def resync_cards_from_refs(db: Any, shot: Any) -> bool:
    """After reference images are replaced / removed / moved: drop stale auto-filled card text, then
    re-apply descriptions from the shot's remaining analyzed images (if any)."""
    if shot is None:
        return False
    from app.services.shot_refs import list_shot_refs

    changed = clear_auto_cards(db, shot)
    refs = list_shot_refs(db, shot.id)
    if any(load_vision(r) for r in refs):
        changed = apply_vision_to_cards(db, shot, refs=refs) or changed
    return changed


def vision_entries_for_refs(db: Any, shot: Any) -> list[dict]:
    """Parsed vision entries for every analyzed reference image of a shot, in display order."""
    from app.services.shot_refs import generation_refs

    out: list[dict] = []
    for r in generation_refs(db, shot)["all"]:
        v = load_vision(r)
        if not v:
            continue
        desc = vision_description_en(v)
        if not desc:
            continue
        summary = _clean_str(v.get("summary"), 600)
        subs_clean = [_clean_str(s, 400) for s in (v.get("subjects") or []) if _clean_str(s, 400)]
        if looks_like_studio_scene(summary):
            summary = "; ".join(subs_clean[:2])
        out.append({
            "id": r.id, "role": r.role, "name": r.original_name,
            "summary": summary,
            "subjects": subs_clean,
            "scene": _clean_str(v.get("scene"), 500), "lighting": _clean_str(v.get("lighting"), 400),
            "camera": _clean_str(v.get("camera"), 300), "action": _clean_str(v.get("action"), 400),
            "style": _clean_str(v.get("style"), 300),
            "description_en": desc,
        })
    return out
