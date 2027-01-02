"""Generate a shot's visual prompt after its edit and image roles are saved."""
import json
import re

from sqlalchemy.orm import Session

from app.adapters.llm import get_effective_llm_settings, get_llm_provider
from app.db.models import AssetImage, Character, Prop, Scene, Shot
from app.services.prompt_translate import _complete_text, _unwrap_translation_text, translate_offline
from app.services.shot_refs import generation_refs
from app.services.storyboard import shot_character_ids, shot_prop_ids

MODE_GUIDANCE = {
    "t2va": "Describe the visible subjects, setting, lighting, framing, action and camera movement explicitly. There are no input images.",
    "ref2va": "The reference images already define appearance, clothing, objects, setting and style. Do not redescribe them. Describe only the shot's evolving body movements, facial expressions and subtle gestures, camera position and movement, and motivated changes in lighting. References are not exact start or end frames.",
    "fl2va": "The supplied keyframes already define appearance and setting. Do not redescribe them. Describe the continuous body movement, facial expressions, subtle gestures, camera position and movement, and motivated lighting changes connecting the supplied endpoints. If only one endpoint is supplied, respect it without inventing another image.",
}

_MOTION_PHRASES = {
    "盘腿坐": "The subject sits cross-legged", "坐下": "The subject sits down",
    "站起": "The subject rises", "起身": "The subject rises",
    "握紧": "The subject tightens their grip", "松开": "The subject releases their grip",
    "推开": "The subject pushes forward", "拉开": "The subject pulls back",
    "敲打": "The subject strikes repeatedly", "敲": "The subject taps",
    "断成两截": "The object snaps into two pieces", "断裂": "The object breaks",
    "皱眉": "The brows knit together", "眉头紧锁": "The brows draw tightly together",
    "微笑": "A slight smile forms", "愣住": "The subject freezes in surprise",
    "瞪大眼睛": "The eyes widen", "眨眼": "The subject blinks",
    "低头": "The subject lowers their head", "抬头": "The subject raises their head",
    "回头": "The subject turns their head back", "转身": "The subject turns around",
    "盯住": "The subject fixes their gaze", "凝视": "The subject holds their gaze",
    "伸手": "The subject reaches out", "抬手": "The subject raises a hand",
    "走近": "The subject walks closer", "后退": "The subject steps back",
    "奔跑": "The subject runs", "颤抖": "The subject trembles",
    "光线变暗": "The light dims", "灯光变暗": "The light dims",
    "光线渐亮": "The light gradually brightens", "灯光闪烁": "The light flickers",
}
_MOTION_RE = re.compile("|".join(re.escape(k) for k in sorted(_MOTION_PHRASES, key=len, reverse=True)))


def _offline_motion(action: str) -> str:
    """Conservative fallback using only recognized motion phrases in source order."""
    return " ".join(_MOTION_PHRASES[m.group()] + "." for m in _MOTION_RE.finditer(action))


def shot_prompt_mode(db: Session, shot: Shot) -> str:
    refs = generation_refs(db, shot)
    if refs["first_frame"] or refs["last_frame"]:
        return "fl2va"
    return "ref2va" if refs["reference"] else "t2va"


def picture_bindings(db: Session, shot: Shot, mode: str) -> list[dict]:
    """Use the same ordered inputs as tela: keyframes or the first three references."""
    refs = generation_refs(db, shot)
    ordered = (refs["first_frame"][:1] + refs["last_frame"][:1] if mode == "fl2va"
               else refs["reference"][:3] if mode == "ref2va" else [])
    bindings = []
    models = {"character": Character, "scene": Scene, "prop": Prop}
    for index, ref in enumerate(ordered, 1):
        match = re.search(r"asset_image_id=([a-fA-F0-9-]+)", ref.note or "")
        image = db.get(AssetImage, match.group(1)) if match else None
        asset = (db.get(models[image.asset_type], image.asset_id)
                 if image and image.project_id == shot.project_id and image.asset_type in models else None)
        bindings.append({
            "picture": f"<Picture {index}>", "role": ref.role,
            "asset_type": image.asset_type if asset else None,
            "asset_name": asset.name if asset else None,
            "filename": ref.original_name,
        })
    return bindings


def _with_picture_references(prompt: str, images: list[dict]) -> str:
    """Ensure every supplied picture is referenced and reject nonexistent indices."""
    if len(prompt) > 5500:
        prompt = prompt[:5500].rsplit(" ", 1)[0]
    found = {int(n) for n in re.findall(r"<Picture\s+(\d+)>", prompt, flags=re.I)}
    if any(n < 1 or n > len(images) for n in found):
        raise ValueError("模型引用了不存在的图片编号，请重试")
    prompt = re.sub(r"<Picture\s+(\d+)>", lambda m: f"<Picture {int(m.group(1))}>", prompt, flags=re.I)
    kinds = {"character": "character", "scene": "setting", "prop": "object"}
    for index, image in enumerate(images, 1):
        if index in found:
            continue
        if image["role"] == "first_frame":
            sentence = f"Begin on <Picture {index}>."
        elif image["role"] == "last_frame":
            sentence = f"End on <Picture {index}>."
        else:
            kind = kinds.get(image["asset_type"], "visual reference")
            sentence = f"Use <Picture {index}> as the {kind} reference."
        prompt += " " + sentence
    return prompt


def generate_visual_prompt(db: Session, shot: Shot) -> tuple[str, str, str]:
    """Return English visual text, input mode and a user-facing generation note."""
    mode = shot_prompt_mode(db, shot)
    images = picture_bindings(db, shot, mode)
    characters = [db.get(Character, cid) for cid in shot_character_ids(db, shot.id)]
    scene = db.get(Scene, shot.scene_id) if shot.scene_id else None
    props = [db.get(Prop, pid) for pid in shot_prop_ids(db, shot.id)]
    data = {
        "mode": mode, "action": shot.action, "purpose": shot.narrative_purpose,
        "shot_size": shot.shot_size, "camera_angle": shot.camera_angle,
        "camera_motion": shot.camera_motion, "duration_ms": shot.duration_ms,
        "characters": [{"name": c.name, "description": c.description, "appearance": c.appearance, "wardrobe": c.wardrobe} for c in characters if c],
        "scene": {"name": scene.name, "environment": scene.environment, "lighting": scene.lighting} if scene else None,
        "props": [{"name": p.name, "description": p.description} for p in props if p],
        "images": images,
    }
    if mode != "t2va":
        # Asset names identify actors and objects without repeating their visual designs.
        data["characters"] = [{"name": c.name} for c in characters if c]
        data["scene"] = None
        data["props"] = [{"name": p.name} for p in props if p]
    system = (
        "你是视频镜头视觉提示词编写师。根据提供的已保存分镜和资产写一段纯英文视觉提示词。"
        "准确描述可见动作、动作变化、表情、景别、机位、运镜与必要的环境光线。"
        "保持资产设定一致，避免添加未给出的服饰、人物、物件和事件。不要写台词或字幕。"
        "有图片时按时间顺序描述可见的肢体动作、面部表情、眼神与微动作、机位和运镜变化。"
        "尽量明确手臂、手指、头部、躯干和重心的动作轨迹，以及眉眼、嘴角的可见变化。"
        "光线仅描述镜头中有依据的变化，未变化时保持连续；不要凭空添加事件。"
        "图片已按镜头关联资产编号，无需识图。根据 images 中的资产名称匹配动作主体，"
        "在英文正文中直接使用对应的 <Picture 1>、<Picture 2> 等标记指代主体或场景。"
        "首帧和尾帧按 role 指定的时间使用。未知图片身份时不要猜测。"
        "禁止复述图片中的外貌、服装、场景布置、色彩和物件细节。"
        "只输出英文正文，不要标题、JSON 或代码块。"
        + MODE_GUIDANCE[mode]
    )
    eff = get_effective_llm_settings()
    if eff.get("provider") == "openai_compatible" and eff.get("base_url"):
        provider = get_llm_provider("openai_compatible")
        raw = _complete_text(provider, system, json.dumps(data, ensure_ascii=False), timeout_s=min(90.0, float(eff.get("timeout_s") or 60)))
        prompt = _unwrap_translation_text(raw)
        if not prompt or re.search(r"[\u3400-\u9fff]", prompt) or len(prompt.split()) < 8:
            raise ValueError("模型未返回有效的英文视觉提示词，请重试")
        return _with_picture_references(prompt, images)[:6000], mode, "已按镜头动作及图片编号生成英文提示词"

    # Keep offline operation available, and explicitly identify the limited translation.
    from app.adapters.video_models import is_english
    action = (shot.action or "").strip()
    if mode != "t2va":
        translated = action if is_english(action) else _offline_motion(action)
        if not translated:
            raise ValueError("未识别到可用的动作描述，请补充动作或配置大模型后重试")
        if not is_english(action):
            from app.services.h3_prompt import _motion_sentence, _size_angle
            translated = f"{_size_angle(shot.shot_size, shot.camera_angle)}. {translated} {_motion_sentence(shot.camera_motion)}"
        return _with_picture_references(translated, images)[:6000], mode, "已使用本地动作词组，请核对图片编号和动作"
    translated = action if is_english(action) else translate_offline(action)
    if (not translated or re.search(r"[\u3400-\u9fff]", translated)
            or translated == "Cinematic film shot, dynamic composition, photorealistic detail, natural lighting, shallow depth of field, film grain."):
        raise ValueError("本地词组无法准确转换此镜头，请先配置大模型后重试")
    parts = [translated, MODE_GUIDANCE[mode]]
    return " ".join(parts)[:6000], mode, "未配置大模型，已使用本地词组映射，请检查动作与细节"
