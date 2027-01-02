"""Story -> Scene -> Shot hierarchical planning, JSON Schema validation, and job execution (T204)."""
import json
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

ALLOWED_SIZES = {"extreme_wide", "wide", "medium", "close_up", "extreme_close_up", "custom"}
ALLOWED_ANGLES = {"eye_level", "low_angle", "high_angle", "overhead", "dutch", "over_shoulder", "pov", "worm_eye", "profile", "three_quarter", "custom"}
ALLOWED_MOTIONS = {"static", "pan", "tilt", "dolly_in", "dolly_out", "tracking", "handheld", "arc", "crane_up", "crane_down", "whip_pan", "steadicam", "custom"}


class PlannedShot(BaseModel):
    model_config = ConfigDict(extra="ignore")
    scene_label: str = ""
    shot_size: str = "medium"
    camera_angle: str = "eye_level"
    camera_motion: str = "static"
    action: str = Field(min_length=1, max_length=2000)
    visual_prompt: str = Field(default="", max_length=3000)
    character_names: list[str] = Field(default_factory=list, max_length=12)
    prop_names: list[str] = Field(default_factory=list, max_length=20)
    narrative_purpose: str = ""
    duration_ms: int = Field(default=5000, gt=0, le=600000)


def _clip(v: object, n: int) -> str:
    return str(v if v is not None else "").strip()[:n]


class PlannedCharacter(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str = ""
    description: str = ""
    appearance_en: str = ""
    wardrobe_en: str = ""
    image_prompt_en: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, v: object) -> object:
        if isinstance(v, str):
            return {"name": v}
        if isinstance(v, dict):
            return {
                "name": _clip(v.get("name"), 80), "description": _clip(v.get("description"), 1000),
                "appearance_en": _clip(v.get("appearance_en") or v.get("appearance"), 1000),
                "wardrobe_en": _clip(v.get("wardrobe_en") or v.get("wardrobe"), 1000),
                "image_prompt_en": _clip(v.get("image_prompt_en") or v.get("image_prompt"), 2400),
            }
        return v


class PlannedScene(BaseModel):
    model_config = ConfigDict(extra="ignore")
    scene_label: str = ""
    name: str = ""
    location: str = ""
    summary: str = ""
    environment_en: str = ""
    lighting_en: str = ""
    image_prompt_en: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, v: object) -> object:
        if isinstance(v, str):
            return {"summary": v}
        if isinstance(v, dict):
            return {
                "scene_label": _clip(v.get("scene_label"), 40), "name": _clip(v.get("name"), 80),
                "location": _clip(v.get("location"), 200), "summary": _clip(v.get("summary") or v.get("description"), 1000),
                "environment_en": _clip(v.get("environment_en"), 1000), "lighting_en": _clip(v.get("lighting_en"), 600),
                "image_prompt_en": _clip(v.get("image_prompt_en") or v.get("image_prompt"), 2400),
            }
        return v


class PlannedStoryboard(BaseModel):
    model_config = ConfigDict(extra="ignore")
    story_summary: str = ""
    characters: list[PlannedCharacter] = Field(default_factory=list)
    scenes: list[PlannedScene] = Field(default_factory=list)
    props: list[dict] = Field(default_factory=list)
    shots: list[PlannedShot] = Field(min_length=1, max_length=100)


SYSTEM_PROMPT = (
    "你是一位资深电影导演与分镜师，擅长把复杂中文剧本、对话或歌词意境拆成可拍摄/可生成的电影分镜。\n"
    "【核心分镜法则】\n"
    "1. 叙事节拍拆解：一个镜头只表达一个明确的视觉动作、反应或情绪点，严禁把三个连续动作塞进同一句话。"
    "复杂动作按「动作起势 → 关键接触/特写细节 → 人物反应」分拍拆解。\n"
    "2. 对话戏语法（Shot / Reverse-Shot）：先用双人全景或中景（master shot）交代人物位置关系；随后按对话轮次给说话者过肩/中近景、"
    "倾听者特写反应交替，重要转折给单人特写。同场景遵守 180 度轴线，人物视线方向前后一致。\n"
    "3. 景别、机位与运镜多样化（强制要求）：相邻两个镜头不得连续使用相同的 shot_size + camera_angle，"
    "且尽量不让相邻两个镜头的 camera_motion 重复；整场 static 固定镜头占比控制在 25% 以内，"
    "主动在推镜 dolly_in、拉远 dolly_out、横摇 pan、俯仰摇 tilt、跟拍 tracking、环绕 arc、升降 crane_up/crane_down、"
    "甩镜 whip_pan、手持呼吸感 handheld 之间交替，并让机位角度（平视 eye_level、仰视 low_angle、俯视 high_angle、"
    "顶视 overhead、倾斜 dutch、过肩 over_shoulder、主观视角 pov、极低仰拍 worm_eye）随情绪变化，避免单调平推。\n"
    "4. 时长节奏（duration_ms 整数毫秒）：大全景/氛围空镜 3500~5000ms；对话单句 3000~4500ms；特写反应/细节插入 2000~3500ms；"
    "激烈动作 2000~3000ms。避免超过 8000ms 的单镜头。\n"
    "5. 视觉资产引用：上下文提供视觉资产编号时，每镜头必须引用对应 CHAR-### / SCENE-###；不要重复抄写角色固定外貌、服装或场景固定布置，只写本镜头独有动作、状态和变化。"
    "编号是对项目视觉资产库的引用；镜头仍需通过 character_names 与 scene_label 字段绑定真实资产。严禁临时换装、改年龄或改变场景固定物件位置。\n"
    "6. 双语文本分离（极其重要）：\n"
    "   - action（中文字符串）：写给剧组与创作者看的简洁画面说明（20~45字）。对话戏写「谁在什么情绪下说话/反应」，不要直接抄长台词整段；"
    "   - visual_prompt（英文字符串，写给文生视频模型的纯英文视觉提示，80~150 个英文单词，不含任何中文）："
    "必须强化以下三类细节——"
    "① 具体肢体动作与发力过程：写清手、臂、肩、头、腰腿的具体动作轨迹与连续变化（例如 'hands trembling as they slowly reach toward..., shoulders tightening, chest rising sharply...'），严禁只写 'stands' / 'looks' 等笼统词；"
    "② 微表情与情绪外化：具体写眼神方向与神采、眉毛、眼睑、嘴角与面部肌肉变化（例如 'eyebrows knitted tightly, pupils dilating slightly, lips pursing then parting in a gasp, cheek muscles twitching'），让人物情绪在镜头里可读；"
    "③ 机位与运镜的视觉效果：明确写出景别、机位高低/角度与镜头运动方向速度（如 'low-angle tracking shot circling slowly around...', 'over-the-shoulder shot with a gentle push-in toward...'），并与 shot_size / camera_angle / camera_motion 字段保持一致。"
    "同时保持主体外貌服装、环境光线一致；开头写 'Referenced assets: CHAR-001, SCENE-001' 并替换为该镜头实际关联的资产编号。严禁在 visual_prompt 中写入对话台词文字或字幕文字（AI 视频模型看不懂台词），说话镜头写 'lips moving as if speaking, expressive eyes'；\n"
    "   - narrative_purpose：本镜头的剧作/叙事功能（例如「交代空间关系」「过肩镜头呈现甲的质问」「特写揭示乙隐瞒真相的微表情」）。\n"
    "7. 角色与场景设定卡（用于自动建卡与跨镜头一致性）：\n"
    "   - characters：列出剧本中所有有名字或反复出现的人物（MV/意境里的「孤独身影」等也算，给一个简短中文称呼如「草原旅人」）。"
    "已在视觉圣经中给出的角色必须沿用原名，不要改名或重复创建。appearance_en / wardrobe_en 用英文写可直接拼进视频提示词的固定外貌与服装"
    "（年龄段、性别、发型发色、脸部特征、体型；服装款式颜色材质），每个镜头 visual_prompt 里该角色的外貌服装措辞要与此一致；\n"
    "每个角色还必须提供独立的 image_prompt_en，使用字段式英文结构：Character ID、Character Name、Age / Facial Age、Height / Body Proportions、"
    "Face / Features / Skin Tone、Hair、Clothing、Accessories、Overall Presence、Visual Style、Reference Image Composition、Negative Constraints。"
    "要求单一角色全身、服装/发型/配件清楚、正面四分之三、自然站姿、纯色浅灰影棚背景、柔和均匀光；排除其他人物、文字、水印和拼版。"
    "不得补造剧本没有的服饰和配件；未说明字段写 Not specified in source; do not invent。角色编号由资产库在入库时统一分配。\n"
    "   - scenes：每个场景给一个简短中文名 name（如「深夜咖啡馆」「清晨草原」）、location 中文地点、summary 中文氛围，"
    "environment_en 英文环境描述、lighting_en 英文时间与光线描述；另外提供完整字段式 image_prompt_en：Scene ID、Scene Name、Space Type、Architecture、"
    "Spatial Layout、Fixed Objects、Main Palette、Lighting、Time、Camera Viewpoint、Visual Style、Negative Constraints。默认无人物，明确摄影机观察方向，"
    "固定物件只取自剧本，空间结构清晰，不要增加剧本中没有的物件，不要拼接多个场景。场景资产编号由资产库入库时统一分配；shots 的 scene_label 仍引用这里的场景绑定标签；\n"
    "   - props：提取反复出现或影响动作的道具，输出 name、description、image_prompt_en。提示词描述材质、形状、颜色、尺寸比例、固定细节，单件道具、浅灰背景、柔和光线，无文字水印，不添加剧本未出现的部件。"
    "shots[].prop_names 只填写本镜头实际出现且在 props 中的道具名称。visual_prompt 用 PROP-### 引用固定设计，仅补充镜头中的位置和状态。\n"
    "   - shots[].character_names 只能填写 characters 里出现的名字。\n"
    "【输出格式】\n"
    "只输出一个合法 JSON 对象（不要 Markdown 代码围栏、不要任何解释文字）。结构：\n"
    '{"story_summary": "一句话概括故事梗概与情绪弧线", '
    '"characters": [{"name": "角色中文名", "description": "中文人设（年龄身份性格）", '
    '"appearance_en": "English fixed appearance: age, gender, hair, face, build", "wardrobe_en": "English fixed outfit: garments, colors, materials", '
    '"image_prompt_en": "Character ID: CHAR-001; Character Name: ...; Age / Facial Age: ...; Height / Body Proportions: ...; Face / Features / Skin Tone: ...; Hair: ...; Clothing: ...; Accessories: ...; Overall Presence: ...; Visual Style: ...; Reference Image Composition: ...; Negative Constraints: ..."}], '
    '"scenes": [{"scene_label": "SC01", "name": "场景短名", "location": "中文地点", "summary": "中文时间氛围", '
    '"environment_en": "English environment description", "lighting_en": "English time of day and lighting", '
    '"image_prompt_en": "Scene ID: SCENE-001; Scene Name: ...; Space Type: ...; Architecture: ...; Spatial Layout: ...; Fixed Objects: ...; Main Palette: ...; Lighting: ...; Time: ...; Camera Viewpoint: ...; Visual Style: ...; Negative Constraints: ..."}], '
    '"props": [{"name": "道具中文名", "description": "中文说明", "image_prompt_en": "Prop Name: ...; Shape: ...; Material: ...; Color: ...; Details: ...; Composition: single object, plain background; Negative Constraints: no text, no watermark"}], '
    '"shots": [{"scene_label": "SC01", "shot_size": "extreme_wide|wide|medium|close_up|extreme_close_up", '
    '"camera_angle": "eye_level|low_angle|high_angle|overhead|dutch|over_shoulder|pov|worm_eye|three_quarter", '
    '"camera_motion": "static|pan|tilt|dolly_in|dolly_out|tracking|handheld|arc|crane_up|crane_down|whip_pan|steadicam", '
    '"action": "中文镜头画面描述", "visual_prompt": "English cinematic prompt...", '
    '"character_names": ["出场角色姓名（与设定名一致）"], "prop_names": ["出现的道具名"], "narrative_purpose": "剧作意图", "duration_ms": 3500}]}\n'
    "shots 数量尽量贴近目标镜头数（误差不超过 ±2 个）。"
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
    context: str = "",
) -> dict:
    import time

    from app.adapters.llm import LLMError
    ctx_block = f"【项目视觉圣经（角色与场景设定，必须严格保持一致）】\n{context}\n\n" if context else ""
    user_prompt = (
        f"任务：根据以下中文剧本/歌词/意境资料生成分镜草稿。\n"
        f"目标镜头数：{target_shot_count}\n\n"
        f"{ctx_block}"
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
            prev_key = None
            prev_motion = None
            alt_angles = ["low_angle", "high_angle", "three_quarter", "over_shoulder", "eye_level", "dutch"]
            alt_motions = ["dolly_in", "tracking", "arc", "dolly_out", "handheld", "pan"]
            angle_cursor = 0
            motion_cursor = 0
            for s in parsed.shots[:100]:
                size_v = s.shot_size if s.shot_size in ALLOWED_SIZES else "medium"
                angle_v = s.camera_angle if s.camera_angle in ALLOWED_ANGLES else "eye_level"
                motion_v = s.camera_motion if s.camera_motion in ALLOWED_MOTIONS else "static"
                key = (size_v, angle_v, motion_v)
                # Anti-monotony guard: avoid consecutive identical shot+angle+motion triplets
                if prev_key is not None and key == prev_key:
                    angle_v = alt_angles[angle_cursor % len(alt_angles)]
                    angle_cursor += 1
                    key = (size_v, angle_v, motion_v)
                # If motion is static repeatedly, diversify to keep visual rhythm lively
                if prev_motion == "static" and motion_v == "static":
                    motion_v = alt_motions[motion_cursor % len(alt_motions)]
                    motion_cursor += 1
                    key = (size_v, angle_v, motion_v)
                prev_key = key
                prev_motion = motion_v
                vp = s.visual_prompt.strip()
                # Guard against model echoing Chinese inside visual_prompt (which feeds director_notes)
                if vp and len(re.findall(r"[一-鿿]", vp)) > 8:
                    vp = ""
                shots_out.append({
                    "scene_label": s.scene_label,
                    "shot_size": size_v,
                    "camera_angle": angle_v,
                    "camera_motion": motion_v,
                    "action": s.action.strip(),
                    "visual_prompt": vp,
                    "character_names": [str(c).strip() for c in (s.character_names or []) if str(c).strip()][:8],
                    "prop_names": [str(p).strip() for p in s.prop_names if str(p).strip()][:20],
                    "narrative_purpose": s.narrative_purpose,
                    "duration_ms": s.duration_ms,
                })
            characters_out = []
            seen_names: set[str] = set()
            for c in parsed.characters[:30]:
                nm = c.name.strip()
                if nm and nm not in seen_names:
                    seen_names.add(nm)
                    characters_out.append({
                        "name": nm, "description": c.description.strip(),
                        "appearance_en": c.appearance_en.strip(), "wardrobe_en": c.wardrobe_en.strip(),
                        "image_prompt_en": c.image_prompt_en.strip(),
                    })
            scenes_out = [{
                "scene_label": sc.scene_label.strip(), "name": sc.name.strip(), "location": sc.location.strip(),
                "summary": sc.summary.strip(), "environment_en": sc.environment_en.strip(), "lighting_en": sc.lighting_en.strip(),
                "image_prompt_en": sc.image_prompt_en.strip(),
            } for sc in parsed.scenes[:60]]
            return {"story_summary": parsed.story_summary, "characters": characters_out, "scenes": scenes_out,
                    "props": parsed.props[:60], "shots": shots_out}
        except (ValueError, ValidationError) as exc:
            last_error = str(exc).splitlines()[0]
            if attempt < max_retries:
                user_prompt += "\n上次输出未通过 JSON Schema 校验，请务必输出符合要求的纯 JSON 对象。"
                time.sleep(min(0.2, 0.05 * (2 ** attempt)))
                continue
            raise RuntimeError(f"LLM 分镜 JSON Schema 校验失败（重试 {max_retries} 次后放弃）：{last_error}") from exc
    raise RuntimeError(last_error)
