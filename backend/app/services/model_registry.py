"""Model registry (fictional seed models only), compatibility checks and prompt compilation."""
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.video_models import NO_ENGLISH_WARNING, get_model_adapter, is_english
from app.api.errors import ApiError
from app.db.models import Character, CompiledPrompt, ModelCapabilityEvidence, ModelVersion, Scene, Shot
from app.services.storyboard import shot_character_ids

CHECKED_DATE = datetime(2026, 12, 30, tzinfo=UTC)
OMNI_DOC_URL = "https://ai.google.dev/gemini-api/docs/omni"
VEO_DOC_URL = "https://ai.google.dev/gemini-api/docs/video"
SEEDANCE_DOC_URL = "https://www.volcengine.com/docs/82379/1520757"
RUNWAY_OPENAPI_URL = "https://docs.dev.runwayml.com/openapi.json"
RUNWAY_API_REF_URL = "https://docs.dev.runwayml.com/api/"
KLING_T2V_DOC_URL = "https://kling.ai/document-api/api/video/3-0-omni/text-to-video"
KLING_I2V_DOC_URL = "https://kling.ai/document-api/api/video/3-0-omni/image-to-video"
OPENAI_OPENAPI_URL = "https://raw.githubusercontent.com/openai/openai-openapi/master/openapi.yaml"

# Verified strictly from official documentation on 2026-12-30. Unknown/unlisted capabilities stay None.
REAL_MODEL_SEEDS = [
    {
        "model": {
            "provider": "google_gemini", "model_key": "gemini-omni-1.2-flash", "version_label": "1.2-flash (2026-12 verified)",
            "support_level": "prompt_export", "verification_status": "partial",  # partial: durations/aspect/res/refs verified; other nuances unlisted
            "documentation_url": OMNI_DOC_URL,
            "capabilities": {
                "text_to_video": True, "image_to_video": True, "first_frame": True, "last_frame": True,
                "reference_images": True, "native_audio": True,
            },
            "constraints": {
                "durations_ms": None,  # discrete fixed list not limited to 5 steps; use duration_ms_range + whole seconds rule
                "duration_ms_range": [3000, 15000],
                "duration_whole_seconds_only": True,
                "aspect_ratios": ["16:9", "9:16"],
                "resolutions": ["360p", "720p", "1080p", "4k"],
                "first_last_frame_max_duration_ms": 10000,
                "reference_image_max_count": 6,
            },
            "verified_at": CHECKED_DATE,
        },
        "evidence": [
            ("text_to_video", OMNI_DOC_URL, "官方文档 Text to video generation 章节：支持文本提示词生成带音频视频"),
            ("durations_ms_range", OMNI_DOC_URL, "官方 Control video duration：response_format.duration 支持任意 3 到 15 整秒（默认 10s，即 3000-15000ms 整秒）"),
            ("aspect_ratios", OMNI_DOC_URL, "官方 Control aspect ratio 示例注释 Supported values: '9:16', '16:9'，默认 16:9"),
            ("resolutions", OMNI_DOC_URL, "官方 Output resolution 表格：360p、720p(default)、1080p(upscaled)、4k(upscaled)"),
            ("first_last_frame", OMNI_DOC_URL, "官方 First and last frame interpolation：input 传两张图实现首尾帧插值，时长限 3~10 秒；单图生成最长 15 秒"),
            ("reference_images", OMNI_DOC_URL, "官方说明：最多支持 6 张参考图保持角色/物体一致性（每个角色最多 3 张、最多 2 个角色共 6 张）"),
            ("native_audio", OMNI_DOC_URL, "官方说明：generate synchronized video and native audio"),
        ],
    },
    {
        "model": {
            "provider": "volcengine_ark", "model_key": "doubao-seedance-2-0-260128", "version_label": "260128 (2026-12 verified)",
            "support_level": "prompt_export", "verification_status": "partial",
            "documentation_url": SEEDANCE_DOC_URL,
            "capabilities": {
                "text_to_video": True, "image_to_video": True, "first_frame": True, "last_frame": True,
                "reference_images": True, "native_audio": True,
            },
            "constraints": {
                "durations_ms": None,
                "duration_ms_range": [4000, 15000],
                "duration_whole_seconds_only": True,
                "aspect_ratios": ["16:9", "4:3", "1:1", "3:4", "9:16", "21:9"],  # + adaptive (文生视频等常规模式)
                "resolutions": ["480p", "720p", "1080p", "4k"],
                "reference_image_max_count": 9,
            },
            "verified_at": CHECKED_DATE,
        },
        "evidence": [
            ("model_id", SEEDANCE_DOC_URL, "官方创建视频生成任务 API 文档示例模型 ID：doubao-seedance-2-0-260128"),
            ("duration_ms_range", SEEDANCE_DOC_URL, "官方 duration integer 参数：Seedance-2.0 系列取值范围 [4, 15] 秒，或 -1 智能选择"),
            ("aspect_ratios", SEEDANCE_DOC_URL, "官方 ratio 参数：可选 16:9、4:3、1:1、3:4、9:16、21:9、adaptive（首尾帧/编辑等任务类型有限制，详见文档）"),
            ("resolutions", SEEDANCE_DOC_URL, "官方 resolution 参数：Seedance-2.0 可选 480p、720p(default)、1080p、4k"),
            ("first_last_frame_and_reference_images", SEEDANCE_DOC_URL, "官方 content.role：首帧 role=first_frame（1 张），首尾帧 first_frame + last_frame（2 张且 role 必填），参考图 role=reference_image（Seedance-2.0 系列 0-9 张）。首/尾帧模式与全模态参考模式互斥不可混用"),
            ("native_audio", SEEDANCE_DOC_URL, "官方 generate_audio boolean：默认 true 生成有声视频（双声道）"),
        ],
    },
    {
        "model": {
            "provider": "runway", "model_key": "gen4.5", "version_label": "api-2024-11-06 (2026-12-30 verified)",
            "support_level": "prompt_export", "verification_status": "partial",
            "documentation_url": RUNWAY_API_REF_URL,
            "capabilities": {
                "text_to_video": True, "image_to_video": None, "first_frame": None,
                "last_frame": None, "reference_images": None, "native_audio": False,  # gen4.5 text_to_video schema has no audio parameter
            },
            "constraints": {
                "durations_ms": None,
                "duration_ms_range": [2000, 10000],
                "duration_whole_seconds_only": True,
                "aspect_ratios": ["16:9", "9:16"],
                "aspect_ratio_values": {"16:9": "1280:720", "9:16": "720:1280"},
                "resolutions": None,
                "prompt_max_chars": 1000,
            },
            "verified_at": CHECKED_DATE,
        },
        "evidence": [
            ("model_and_endpoint", RUNWAY_OPENAPI_URL, "官方 OpenAPI（https://docs.dev.runwayml.com/openapi.json）paths./v1/text_to_video.post requestBody oneOf[title='gen4.5']，model const 'gen4.5'，必填字段 promptText/ratio/duration/model，Header X-Runway-Version 固定 '2024-11-06'"),
            ("duration_ms_range", RUNWAY_OPENAPI_URL, "官方 OpenAPI gen4.5 text_to_video duration：type integer, minimum 2, maximum 10，描述 'Must be an integer from 2 to 10'"),
            ("aspect_ratios", RUNWAY_OPENAPI_URL, "官方 OpenAPI gen4.5 text_to_video ratio enum：['1280:720', '720:1280']（即 16:9 与 9:16）"),
            ("prompt_max_chars", RUNWAY_OPENAPI_URL, "官方 OpenAPI gen4.5 promptText：minLength 1, maxLength 1000（UTF-16 code units）"),
            ("native_audio", RUNWAY_OPENAPI_URL, "官方 OpenAPI gen4.5 text_to_video 分支 properties 中无 audio 参数（对比 veo3.1 分支显式含 audio: boolean），故 native_audio 记为 False"),
            ("image_to_video", RUNWAY_OPENAPI_URL, "image_to_video 端点存在（gen4.5 ratio 支持更多枚举含 1:1 等），但当前适配器只核实并支持文生视频主分支，image_to_video 细项留 null 待补充"),
        ],
    },
    {
        "model": {
            "provider": "kling", "model_key": "kling-3.0", "version_label": "3.0 (2026-12-30 verified)",
            "support_level": "prompt_export", "verification_status": "partial",
            "documentation_url": KLING_T2V_DOC_URL,
            "capabilities": {
                "text_to_video": True, "image_to_video": True, "first_frame": True, "last_frame": True,
                "reference_images": None, "native_audio": True,
            },
            "constraints": {
                "durations_ms": [3000, 4000, 5000, 6000, 7000, 8000, 9000, 10000, 11000, 12000, 13000, 14000, 15000],
                "aspect_ratios": ["16:9", "9:16", "1:1"],
                "resolutions": ["720p", "1080p", "4k"],
                "prompt_max_chars": 3072,
                "prompt_recommended_chars": 2500,
            },
            "verified_at": CHECKED_DATE,
        },
        "evidence": [
            ("endpoint_and_model", KLING_T2V_DOC_URL, "Playwright 真实浏览器渲染官方文档：Create Task POST https://api-singapore.klingai.com/text-to-video/kling-3.0，Authorization: Bearer ${KLING_API_KEY}"),
            ("durations_ms", KLING_T2V_DOC_URL, "官方文档 settings.duration (int, default 5)：枚举值 3,4,5,6,7,8,9,10,11,12,13,14,15 秒"),
            ("aspect_ratios", KLING_T2V_DOC_URL, "官方文档 settings.aspect_ratio (string, default 16:9)：枚举值 16:9, 9:16, 1:1"),
            ("resolutions", KLING_T2V_DOC_URL, "官方文档 settings.resolution (string, default 720p)：枚举值 720p, 1080p, 4k"),
            ("audio", KLING_T2V_DOC_URL, "官方文档 settings.audio (string, default off)：枚举 native（生成同步原声）或 off（无声）"),
            ("prompt", KLING_T2V_DOC_URL, "官方文档 prompt：正负向描述均可写于 prompt 中，最长 3072 字符（建议 ≤2500），支持多镜头格式 'shot n, m, words;'（1~6 个镜头）"),
            ("first_last_frame", KLING_I2V_DOC_URL, "官方 Image to Video 文档：contents 数组元素 type 支持 prompt / first_frame / last_frame / element；first_frame 必填，last_frame 可选；仅首帧或首尾帧生视频支持，不支持仅尾帧"),
        ],
    },
]

SHOT_SIZE_LABELS = {
    "extreme_wide": "Extreme wide shot", "wide": "Wide shot", "medium": "Medium shot",
    "close_up": "Close-up shot", "extreme_close_up": "Extreme close-up shot", "custom": "Custom framing",
}
ANGLE_LABELS = {
    "eye_level": "eye-level camera", "low_angle": "low-angle camera", "high_angle": "high-angle view",
    "overhead": "overhead top-down view", "dutch": "dutch-angle tilt", "custom": "custom camera angle",
}
MOTION_LABELS = {
    "static": "static camera", "pan": "panning camera", "tilt": "tilting camera",
    "dolly_in": "slow dolly in", "dolly_out": "dolly out", "tracking": "tracking shot",
    "handheld": "handheld camera movement", "custom": "custom camera movement",
}

SEED_MODELS = [
    {
        "provider": "example_provider",
        "model_key": "fictional_video_alpha",
        "version_label": "v1.0-fictional",
        "support_level": "prompt_export",
        "verification_status": "partial",
        "documentation_url": "https://example.invalid/docs/fictional_video_alpha",
        "capabilities": {
            "text_to_video": True, "image_to_video": True, "first_frame": True,
            "last_frame": None, "reference_images": True, "native_audio": None,
        },
        "constraints": {
            "durations_ms": [3000, 5000, 8000, 10000],
            "aspect_ratios": ["16:9", "9:16"],
            "resolutions": ["720p", "1080p"],
        },
    },
    {
        "provider": "example_provider",
        "model_key": "fictional_video_beta",
        "version_label": "v0.9-fictional",
        "support_level": "prompt_export",
        "verification_status": "unverified",
        "documentation_url": None,
        "capabilities": {
            "text_to_video": None, "image_to_video": None, "first_frame": None,
            "last_frame": None, "reference_images": None, "native_audio": None,
        },
        "constraints": {"durations_ms": None, "aspect_ratios": None, "resolutions": None},
    },
]


def ensure_seed_models(db: Session) -> None:
    for seed in SEED_MODELS:
        exists = db.scalar(select(ModelVersion).where(
            ModelVersion.provider == seed["provider"],
            ModelVersion.model_key == seed["model_key"],
            ModelVersion.version_label == seed["version_label"],
        ))
        if not exists:
            db.add(ModelVersion(**seed))

    # Verified real model versions + official documentation evidence rows
    for entry in REAL_MODEL_SEEDS:
        data = entry["model"]
        mv = db.scalar(select(ModelVersion).where(
            ModelVersion.provider == data["provider"],
            ModelVersion.model_key == data["model_key"],
            ModelVersion.version_label == data["version_label"],
        ))
        if not mv:
            mv = ModelVersion(**data)
            db.add(mv)
            db.flush()
        for cap_key, url, notes in entry["evidence"]:
            dup = db.scalar(select(ModelCapabilityEvidence).where(
                ModelCapabilityEvidence.model_version_id == mv.id,
                ModelCapabilityEvidence.capability_key == cap_key,
                ModelCapabilityEvidence.source_url == url,
            ))
            if not dup:
                db.add(ModelCapabilityEvidence(
                    model_version_id=mv.id, capability_key=cap_key, source_url=url,
                    source_type="official_doc", checked_at=CHECKED_DATE, notes=notes,
                ))

    # Record Veo 3.1 Preview shutdown notice from official doc so users never rely on a dead model ID.
    veo = db.scalar(select(ModelVersion).where(
        ModelVersion.provider == "google_gemini", ModelVersion.model_key == "veo-3.1-generate-preview",
        ModelVersion.version_label == "preview-deprecated-20261022",
    ))
    if not veo:
        veo = ModelVersion(
            provider="google_gemini", model_key="veo-3.1-generate-preview", version_label="preview-deprecated-20261022",
            support_level="prompt_export", verification_status="deprecated", documentation_url=VEO_DOC_URL,
            verified_at=CHECKED_DATE,
            capabilities={k: None for k in ["text_to_video", "image_to_video", "first_frame", "last_frame", "reference_images", "native_audio"]},
            constraints={"durations_ms": None, "aspect_ratios": None, "resolutions": None},
        )
        db.add(veo)
        db.flush()
        db.add(ModelCapabilityEvidence(
            model_version_id=veo.id, capability_key="lifecycle_status", source_url=VEO_DOC_URL,
            source_type="official_doc", checked_at=CHECKED_DATE,
            notes="Gemini API 官方视频文档 noscript 正文明确：Veo 3.1 Preview（veo-3.1-generate-preview / fast / lite）已于 2026-10-22 停服，请迁移至 Gemini Omni Flash (gemini-omni-1.2-flash) 或企业平台 GA 模型。因此所有能力参数保持 null 不沿用旧值。",
        ))

    # Sora 2 records: OpenAI official OpenAPI spec explicitly documents shutdown on September 24, 2026.
    # Capability constraints are recorded from official OpenAPI but verification_status is deprecated so users do not call a shut-down endpoint.
    for model_key, label in [('sora-2', 'sora-2 (shut down 2026-09-24)'), ('sora-2-pro', 'sora-2-pro (shut down 2026-09-24)')]:
        sora = db.scalar(select(ModelVersion).where(
            ModelVersion.provider == 'openai_sora', ModelVersion.model_key == model_key, ModelVersion.version_label == label,
        ))
        if not sora:
            sora = ModelVersion(
                provider='openai_sora', model_key=model_key, version_label=label,
                support_level='prompt_export', verification_status='deprecated', documentation_url=OPENAI_OPENAPI_URL,
                verified_at=CHECKED_DATE,
                capabilities={
                    'text_to_video': None, 'image_to_video': None, 'first_frame': None,
                    'last_frame': None, 'reference_images': None, 'native_audio': None,
                },
                constraints={
                    'historical_durations_ms': [4000, 8000, 12000], 'historical_size': ['720x1280', '1280x720', '1024x1792', '1792x1024'],
                    'durations_ms': None, 'aspect_ratios': None, 'resolutions': None,
                },
            )
            db.add(sora)
            db.flush()
            db.add(ModelCapabilityEvidence(
                model_version_id=sora.id, capability_key='lifecycle_status', source_url=OPENAI_OPENAPI_URL,
                source_type='official_openapi_github', checked_at=CHECKED_DATE,
                notes='OpenAI 官方 GitHub openai-openapi 仓库 openapi.yaml（components.schemas.VideoModel x-openai-enum-deprecations）明确：The Videos API and Sora models shut down on September 24, 2026，POST /videos 接口 deprecated: true。官方 allowed values model: sora-2, sora-2-pro；历史参数 seconds 枚举 [4, 8, 12]、size 枚举 [720x1280, 1280x720, 1024x1792, 1792x1024]、input_reference 单张参考图（image_url 或 file_id 二选一）仅作历史参考保留在 constraints.historical_*，当前可用能力一律记 null。',
            ))

    db.commit()


def model_to_dict(m: ModelVersion) -> dict:
    return {
        "id": m.id,
        "provider": m.provider,
        "model_key": m.model_key,
        "version_label": m.version_label,
        "support_level": m.support_level,
        "verification_status": m.verification_status,
        "verified_at": m.verified_at.isoformat() if m.verified_at else None,
        "documentation_url": m.documentation_url,
        "capabilities": m.capabilities or {},
        "constraints": m.constraints or {},
        "is_fictional_test_model": m.provider == "example_provider",
    }


def get_model_or_404(db: Session, model_version_id: str) -> ModelVersion:
    m = db.get(ModelVersion, model_version_id)
    if not m:
        raise ApiError(404, "MODEL_VERSION_NOT_FOUND")
    return m


def check_compatibility(shot: Shot, project_aspect_ratio: str, model: ModelVersion, char_count: int = 0) -> list[dict]:
    issues: list[dict] = []
    constraints = model.constraints or {}
    caps = model.capabilities or {}

    if model.verification_status in ("unverified", "partial"):
        issues.append({
            "severity": "warning", "code": "MODEL_VERIFICATION_STATUS",
            "field": "verification_status", "expected": "verified", "actual": model.verification_status,
            "explanation": f"模型版本 {model.provider}/{model.model_key} ({model.version_label}) 验证状态为 {model.verification_status}",
            "proposed_action": "核对官方文档确认具体版本能力后再用于正式制作",
        })

    durations = constraints.get("durations_ms")
    dur_range = constraints.get("duration_ms_range")
    if isinstance(dur_range, list) and len(dur_range) == 2:
        if not (dur_range[0] <= shot.duration_ms <= dur_range[1]):
            issues.append({
                "severity": "warning", "code": "DURATION_OUT_OF_RANGE", "field": "duration_ms",
                "expected": dur_range, "actual": shot.duration_ms,
                "explanation": f"镜头时长 {shot.duration_ms}ms 超出该模型已核实的时长区间 {dur_range[0]}~{dur_range[1]}ms（不会自动修改原镜头）",
                "proposed_action": "在平台允许的时长内调整，或保持原值并在目标平台确认",
            })
        elif constraints.get("duration_whole_seconds_only") and shot.duration_ms % 1000 != 0:
            issues.append({
                "severity": "warning", "code": "DURATION_NOT_WHOLE_SECOND", "field": "duration_ms",
                "expected": "整千毫秒（整数秒）", "actual": shot.duration_ms,
                "explanation": f"模型时长参数仅接受整数秒，当前 {shot.duration_ms}ms 非整秒",
                "proposed_action": "导出后在平台指定整数秒时长",
            })
    elif durations is None:
        issues.append({
            "severity": "warning", "code": "CAPABILITY_UNKNOWN", "field": "duration_ms",
            "expected": None, "actual": shot.duration_ms,
            "explanation": "该版本支持的时长范围尚未核实（unknown，非不限时长）",
            "proposed_action": "核对官方资料确认时长限制",
        })
    elif isinstance(durations, list) and shot.duration_ms not in durations:
        issues.append({
            "severity": "warning", "code": "DURATION_NOT_IN_SUPPORTED_LIST", "field": "duration_ms",
            "expected": durations, "actual": shot.duration_ms,
            "explanation": f"模型声明时长档位为 {durations}ms，当前镜头 {shot.duration_ms}ms 不在列表内（不会自动修改原镜头）",
            "proposed_action": "在目标平台手动确认或调整时长，或改用支持该时长的版本",
        })

    ratios = constraints.get("aspect_ratios")
    if ratios is None:
        issues.append({
            "severity": "warning", "code": "CAPABILITY_UNKNOWN", "field": "aspect_ratio",
            "expected": None, "actual": project_aspect_ratio,
            "explanation": "该版本支持的画幅比例尚未核实",
            "proposed_action": "核对官方资料确认画幅限制",
        })
    elif isinstance(ratios, list) and project_aspect_ratio not in ratios:
        issues.append({
            "severity": "warning", "code": "ASPECT_RATIO_UNSUPPORTED", "field": "aspect_ratio",
            "expected": ratios, "actual": project_aspect_ratio,
            "explanation": f"项目画幅 {project_aspect_ratio} 不在模型声明的画幅 {ratios} 内",
            "proposed_action": "导出时标注该限制，由用户在生成平台确认或改画幅",
        })

    if char_count > 0:
        ref_cap = caps.get("reference_images")
        if ref_cap is None:
            issues.append({
                "severity": "info", "code": "CAPABILITY_UNKNOWN", "field": "reference_images",
                "expected": None, "actual": "引用角色设定图", "explanation": "角色参考图输入能力未验证",
                "proposed_action": "确认平台是否支持参考图，必要时手动上传",
            })
        elif ref_cap is False:
            issues.append({
                "severity": "warning", "code": "REFERENCE_IMAGES_UNSUPPORTED", "field": "reference_images",
                "expected": True, "actual": False, "explanation": "镜头引用了角色，但该版本声明不支持参考图输入",
                "proposed_action": "依赖文字描述保持一致性，并人工核对角色外观",
            })
    return issues


def _english_values(*dicts: dict) -> list[str]:
    out: list[str] = []
    for d in dicts:
        d = d or {}
        if is_english(str(d.get("en") or "")):
            out.append(str(d["en"]).strip().rstrip("."))
        for k, v in d.items():
            key = str(k)
            if key != "en" and not key.startswith("_") and not key.endswith("_auto") and v and is_english(str(v)):
                out.append(str(v).strip().rstrip("."))
    return list(dict.fromkeys(out))


_H3_TEMPLATE_HEADERS = (
    "integrated_multimodal_description:", "subject_definitions:", "detailed_description:",
    "retention_analysis:", "overall_soundscape:", "non_diegetic_music:",
)
_STOPWORDS = {
    "the", "and", "with", "from", "that", "this", "have", "into", "onto", "her", "his", "its", "are", "was",
    "were", "for", "she", "him", "they", "them", "their", "there", "some", "very", "soft", "like", "near",
    "over", "under", "while", "wearing", "wears", "worn", "cinematic", "style", "lighting", "shot", "camera",
}


def _keywords(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", (text or "").lower()) if len(w) > 2 and w not in _STOPWORDS}


def texts_overlap(a: str, b: str) -> bool:
    """Loose semantic overlap check between two English descriptions (substring or enough shared keywords)."""
    al, bl = (a or "").lower().strip(), (b or "").lower().strip()
    if not al or not bl:
        return False
    if al in bl or bl in al:
        return True
    wa, wb = _keywords(al), _keywords(bl)
    if not wa or not wb:
        return False
    return len(wa & wb) >= max(2, round(min(len(wa), len(wb)) * 0.3))


def clean_h3_template_text(text: str) -> str:
    """Extract the plain visual body from a previously saved H3 prompt template.

    Saving a compiled prompt to `director_notes` stores the whole H3 template; reusing it verbatim would
    nest templates (`integrated_multimodal_description:` inside another template). Non-template text is
    returned unchanged.
    """
    notes = (text or "").strip()
    if not any(h in notes for h in _H3_TEMPLATE_HEADERS):
        return notes
    body = ""
    idx = notes.find("integrated_multimodal_description:")
    if idx >= 0:
        rest = notes[idx + len("integrated_multimodal_description:"):]
        body = (rest.splitlines()[0] if rest.splitlines() else rest).strip()
    else:
        idx = notes.find("detailed_description:")
        if idx >= 0:
            rest = notes[idx + len("detailed_description:"):]
            for stop in ("overall_soundscape:", "non_diegetic_music:"):
                j = rest.find(stop)
                if j >= 0:
                    rest = rest[:j]
            body = " ".join(ln.strip() for ln in rest.splitlines() if ln.strip())
    if not body:
        return ""
    body = re.sub(
        r"\[(?:reference generation|keyframe completion|video editing|video continuation|audio reuse|audio reference)[^\]]*\]\s*",
        "", body,
    )
    if "[Shot 1]" in body:
        body = body.split("[Shot 1]", 1)[1].strip()
    body = re.sub(r"^Live-action, cinematic, [^.]*\.\s*", "", body)
    body = re.sub(
        r"^(?:extreme wide establishing shot|wide shot|medium shot|close-up shot|extreme close-up shot|custom framing shot),\s*"
        r"(?:at eye level|from a low angle[^,.]*|from a high angle[^,.]*|from a top-down[^,.]*|with a slightly[^,.]*|"
        r"over the shoulder[^,.]*|from a first-person[^,.]*|from an extreme low[^,.]*|from a side profile angle|"
        r"from a three-quarter angle|at a cinematic camera angle)\.\s*",
        "", body, flags=re.I,
    )
    for marker in (" The shot begins", " The shot opens", " The action develops", " The shot evolves",
                   " The shot features", " The main subject", " The subjects", " Setting:",
                   " Keep character appearance consistent", " The camera "):
        j = body.find(marker)
        if j > 0:
            body = body[:j]
    body = re.sub(
        r"<(Subject|Scene|Picture) \d+>",
        lambda m: {"Subject": "the subject", "Scene": "the scene", "Picture": "the reference image"}[m.group(1)],
        body,
    )
    return re.sub(r"\s+", " ", body).strip()[:2400]


def _strip_adapter_tail(notes: str) -> str:
    """Drop trailing adapter boilerplate lines ("Keep character appearance consistent: ...", "Setting: ...")
    that were saved into director_notes by older prompt saves, keeping the actual visual description."""
    lines = notes.splitlines()
    if len(lines) <= 1:
        return notes
    kept = [ln for ln in lines if not ln.strip().startswith(("Keep character appearance consistent:", "Setting:"))]
    if len(kept) == len(lines):
        return notes
    return "\n".join(kept).strip()


def english_visual_of(shot: Shot) -> str:
    """English visual prompt written by the storyboard planner (stored in director_notes), or ''.

    Accepts notes starting with aspect-ratio digits such as '9:16 vertical, medium shot ...' or '16:9 ...',
    while rejecting strings that contain CJK characters (so Chinese never leaks into English prompts).
    Previously saved H3 prompt templates are reduced to their visual body so templates never nest.
    """
    notes = (shot.director_notes or "").strip()
    if re.search(r"[一-鿿㐀-䶿]", notes):
        return ""
    if any(h in notes for h in _H3_TEMPLATE_HEADERS):
        cleaned = clean_h3_template_text(notes)
        return cleaned if len(cleaned) >= 20 and len(cleaned.split()) >= 4 else ""
    notes = _strip_adapter_tail(notes)
    # Short English remarks stay director notes; full planner prompts are 40+ chars and 8+ words.
    if len(notes) >= 40 and len(notes.split()) >= 8 and any(ch.isalpha() and ch.isascii() for ch in notes[:30]):
        return notes
    return ""


def _vision_context(db: Session, shot: Shot) -> dict[str, Any]:
    """Vision descriptions of the shot's reference / first-frame / last-frame images (analyzed via LLM)."""
    from app.services.image_vision import looks_like_studio_scene, vision_entries_for_refs

    entries = vision_entries_for_refs(db, shot)
    ff = next((e for e in entries if e["role"] == "first_frame"), None)
    lf = next((e for e in entries if e["role"] == "last_frame"), None)
    ordered = ([ff] if ff else []) + ([lf] if lf else []) + [e for e in entries if e["role"] not in ("first_frame", "last_frame")]
    subjects: list[str] = []
    for e in ordered:
        for s in e.get("subjects") or []:
            if s and s not in subjects:
                subjects.append(s)
    # Scene/lighting from image descriptions, ignoring studio / seamless photo backdrops of character-sheet refs.
    scene_parts: list[str] = []
    for e in ordered:
        if looks_like_studio_scene(e.get("scene")) or looks_like_studio_scene(e.get("lighting")):
            continue
        for k in ("scene", "lighting"):
            bit = (e.get(k) or "").strip().rstrip(".")
            if bit and not any(bit.lower() in b.lower() or b.lower() in bit.lower() for b in scene_parts):
                scene_parts.append(bit)
    first_frame_en = ff["description_en"] if ff else ""
    last_frame_en = lf["description_en"] if lf else ""
    vision_visual_en = first_frame_en or last_frame_en or (ordered[0]["description_en"] if ordered else "")
    return {
        "reference_vision": entries,
        "vision_subjects_en": subjects,
        "vision_scene_en": ", ".join(scene_parts),
        "vision_scene_parts": scene_parts,
        "first_frame_en": first_frame_en,
        "last_frame_en": last_frame_en,
        "vision_visual_en": vision_visual_en,
    }


def vision_prompt_sentences(ctx: dict[str, Any], *, brief: bool = False) -> list[str]:
    """English sentences describing what the shot's reference / keyframe images actually show."""
    entries = ctx.get("reference_vision") or []
    if not entries:
        return []

    def _short(e: dict) -> str:
        return ((e.get("summary") if brief else e.get("description_en")) or e.get("description_en") or e.get("summary") or "").strip().rstrip(".")

    out: list[str] = []
    ff = next((e for e in entries if e.get("role") == "first_frame"), None)
    lf = next((e for e in entries if e.get("role") == "last_frame"), None)
    refs = [e for e in entries if e.get("role") == "reference"]
    if ff and _short(ff):
        out.append("The first frame shows: " + _short(ff) + ".")
    if lf and _short(lf):
        out.append("The last frame shows: " + _short(lf) + ".")
    for i, e in enumerate(refs, 1):
        if _short(e):
            out.append(f"Reference image {i} shows: {_short(e)}.")
    return out


def english_shot_context(db: Session, shot: Shot) -> dict[str, Any]:
    """English building blocks shared by prompt compilation, ComfyUI submission and tela H3 templates."""
    chars = [c for c in (db.get(Character, cid) for cid in shot_character_ids(db, shot.id)) if c]
    characters_en: list[str] = []
    asset_warnings: list[str] = []
    for c in chars:
        en_traits = _english_values(c.appearance or {}, c.wardrobe or {})
        if not en_traits and is_english(c.description or ""):
            en_traits = [c.description.strip().rstrip(".")]
        if en_traits:
            characters_en.append(", ".join(en_traits))
        else:
            asset_warnings.append(f"[CHARACTER_NO_ENGLISH] 角色「{c.name}」缺少英文外观/服装描述，英文提示词中无法锁定其外貌；可在「角色与场景」页补充英文外观")
    scene = db.get(Scene, shot.scene_id) if shot.scene_id else None
    scene_en = ", ".join(_english_values(scene.environment or {}, scene.lighting or {})) if scene else ""

    vctx = _vision_context(db, shot)
    # Card English is canonical for characters. Image-derived subjects only stand in as characters when the shot
    # has no English character cards at all; object / scene subjects are handled per reference by the templates.
    if not characters_en and vctx["vision_subjects_en"]:
        characters_en = list(vctx["vision_subjects_en"][:3])
    scene_parts = [scene_en] if scene_en else []
    for bit in vctx["vision_scene_parts"]:
        if not any(texts_overlap(bit, p) for p in scene_parts):
            scene_parts.append(bit)
    scene_en_out = ". ".join(p.rstrip(".") for p in scene_parts if p)

    return {
        "visual_en": english_visual_of(shot), "characters_en": characters_en, "scene_en": scene_en_out,
        "asset_warnings": asset_warnings, "characters": chars, "scene": scene,
        "reference_vision": vctx["reference_vision"], "vision_subjects_en": vctx["vision_subjects_en"],
        "vision_scene_en": vctx["vision_scene_en"], "first_frame_en": vctx["first_frame_en"],
        "last_frame_en": vctx["last_frame_en"], "vision_visual_en": vctx["vision_visual_en"],
    }


def english_default_prompt(db: Session, shot: Shot) -> str:
    """Plain English prompt for local generation when the user did not type one (never leaks Chinese action)."""
    ctx = english_shot_context(db, shot)
    img_sents = vision_prompt_sentences(ctx, brief=True)
    if not ctx["visual_en"]:
        act = (shot.action or "").strip()
        from app.adapters.video_models import is_english
        if act and is_english(act):
            base = act
        else:
            from app.services.prompt_translate import translate_offline
            base = translate_offline(act)
        extra = []
        if ctx["characters_en"]:
            extra.append("Characters: " + "; ".join(ctx["characters_en"]))
        if ctx["scene_en"]:
            extra.append("Setting: " + ctx["scene_en"])
        extra.extend(img_sents)
        return (base.rstrip(".") + (", " + ", ".join(extra) if extra else "") + ".").strip()
    parts = [ctx["visual_en"].rstrip(".") + "."]
    if ctx["characters_en"]:
        parts.append("Keep character appearance consistent: " + "; ".join(ctx["characters_en"]) + ".")
    if ctx["scene_en"]:
        parts.append(f"Setting: {ctx['scene_en']}.")
    parts.extend(img_sents)
    return " ".join(parts)


def compile_prompt_for(db: Session, shot: Shot, model: ModelVersion, include_compatibility: bool = True) -> tuple[dict, list[dict]]:
    # Analyze reference / keyframe images lacking a vision caption so characters, scene and prompt follow the pictures
    try:
        from app.services.image_vision import ensure_refs_described
        ensure_refs_described(db, shot, limit=5)
    except Exception:
        pass
    char_ids = shot_character_ids(db, shot.id)
    ectx = english_shot_context(db, shot)
    chars = ectx["characters"]
    characters_en = ectx["characters_en"]
    asset_warnings = ectx["asset_warnings"]
    scene = ectx["scene"]
    scene_en = ectx["scene_en"]
    char_desc = []
    required_assets: list[dict] = []
    for c in chars:
        traits = []
        for src in (c.appearance or {}, c.wardrobe or {}):
            traits.extend(str(v) for v in src.values() if v)
        desc = ", ".join(traits) if traits else (c.description or c.name)
        char_desc.append(f"{c.name} ({desc})")
        required_assets.append({"type": "character_reference", "id": c.id, "name": c.name})

    scene_part = ""
    if scene:
        env = ", ".join(str(v) for v in (scene.environment or {}).values() if v)
        light = ", ".join(str(v) for v in (scene.lighting or {}).values() if v)
        extras = ", ".join(x for x in [env, light] if x)
        scene_part = f"Scene: {scene.name}{' (' + extras + ')' if extras else ''}. "
        required_assets.append({"type": "scene_reference", "id": scene.id, "name": scene.name})

    from app.services.shot_refs import generation_refs
    shot_refs = generation_refs(db, shot)["all"]
    for r in shot_refs:
        required_assets.append({"type": "shot_reference_image", "id": r.id, "name": r.original_name, "role": r.role, "local_path": r.stored_path})

    size_txt = SHOT_SIZE_LABELS.get(shot.shot_size, shot.shot_size)
    angle_txt = ANGLE_LABELS.get(shot.camera_angle, shot.camera_angle)
    motion_txt = MOTION_LABELS.get(shot.camera_motion, shot.camera_motion)

    english_visual = ectx["visual_en"]

    if english_visual:
        parts = [f"{size_txt}, {angle_txt}, {motion_txt}.", english_visual.rstrip(".") + "."]
        if characters_en:
            parts.append("Keep character appearance consistent: " + "; ".join(characters_en) + ".")
        if scene_en:
            parts.append(f"Setting: {scene_en}.")
        positive_prompt = " ".join(parts)
    else:
        parts = [f"{size_txt}, {angle_txt}, {motion_txt}."]
        if scene_part:
            parts.append(scene_part)
        parts.append(shot.action.strip())
        if char_desc:
            parts.append("Characters: " + "; ".join(char_desc) + ".")
        if shot.narrative_purpose:
            parts.append(f"Mood/intent: {shot.narrative_purpose}.")
        # Keep original director intent & constraints visible rather than silently dropping unsupported values.
        positive_prompt = " ".join(parts)
        if shot.director_notes:
            notes_txt = clean_h3_template_text(shot.director_notes)
            if notes_txt:
                positive_prompt += f" Director notes: {notes_txt}."
        for sent in vision_prompt_sentences(ectx):
            if sent not in positive_prompt:
                positive_prompt += " " + sent

    issues = []
    proj = shot.project if shot.project else None
    proj_ratio = proj.aspect_ratio if proj else "16:9"
    if include_compatibility:
        issues = check_compatibility(shot, proj_ratio, model, len(char_ids))

    # Dispatch to model-specific adapter ONLY when the model version is not deprecated/unverified
    # and an adapter has been explicitly verified & registered for this exact (provider, model_key).
    adapter = get_model_adapter(model.provider, model.model_key)
    base_warnings = [f"[{i['code']}] {i['explanation']}" for i in issues if i["severity"] in ("warning", "error")]
    use_adapter = adapter is not None and model.verification_status in ("verified", "partial")
    if not english_visual:
        base_warnings.insert(0, NO_ENGLISH_WARNING)
    base_warnings.extend(asset_warnings)

    extra: dict[str, Any] = {"adapter_used": "generic/unverified-fallback:v1"}
    if use_adapter:
        shot_ctx = {
            "shot_size": shot.shot_size, "camera_angle": shot.camera_angle, "camera_motion": shot.camera_motion,
            "action": shot.action, "narrative_purpose": shot.narrative_purpose, "director_notes": shot.director_notes,
            "duration_ms": shot.duration_ms, "aspect_ratio": proj_ratio, "scene_name": scene.name if scene else "",
            "character_names": [c.name for c in chars if c],
            "base_required_assets": required_assets,
            "visual_en": english_visual, "characters_en": characters_en, "scene_en": scene_en,
            "asset_warnings": asset_warnings,
            "reference_roles": [r.role for r in shot_refs],
            "reference_vision": ectx["reference_vision"],
            "first_frame_en": ectx["first_frame_en"], "last_frame_en": ectx["last_frame_en"],
            "vision_visual_en": ectx["vision_visual_en"],
        }
        caps_payload = {"capabilities": model.capabilities or {}, "constraints": model.constraints or {}, "_compat_issues": issues}
        compiled = adapter.compile(shot_ctx, caps_payload)
        positive_prompt = compiled["positive_prompt"]
        negative_prompt = compiled["negative_prompt"]
        suggested_params = compiled["suggested_parameters"]
        warnings = [f"模型版本验证状态为 {model.verification_status}（部分能力已核实，完整参数请结合官方文档确认）", *compiled["warnings"]]
        template_version = adapter.template_version
        extra["adapter_used"] = compiled["adapter_used"]
    else:
        if model.verification_status != "verified":
            base_warnings.insert(0, f"模型版本能力尚未验证或已停用（{model.verification_status}），输出为通用提示词草稿")
        warnings = base_warnings
        negative_prompt = None
        template_version = "v1"
        suggested_params: dict[str, Any] = {}
        durations = (model.constraints or {}).get("durations_ms")
        if isinstance(durations, list) and shot.duration_ms in durations:
            suggested_params["duration_ms"] = shot.duration_ms
        ratios = (model.constraints or {}).get("aspect_ratios")
        if isinstance(ratios, list) and proj_ratio in ratios:
            suggested_params["aspect_ratio"] = proj_ratio

    snapshot = {
        "id": shot.id, "version": shot.version, "action": shot.action,
        "shot_size": shot.shot_size, "camera_angle": shot.camera_angle,
        "camera_motion": shot.camera_motion, "duration_ms": shot.duration_ms,
        "narrative_purpose": shot.narrative_purpose, "director_notes": shot.director_notes,
        "aspect_ratio": proj_ratio, "character_ids": char_ids, "scene_id": shot.scene_id,
    }
    record = CompiledPrompt(
        shot_id=shot.id,
        model_version_id=model.id,
        template_version=template_version,
        shot_snapshot=snapshot,
        positive_prompt=positive_prompt,
        negative_prompt=negative_prompt,
        required_assets=required_assets,
        suggested_parameters=suggested_params,
        warnings=list(dict.fromkeys(warnings)),
    )
    db.add(record)
    db.flush()

    item = {
        "id": record.id,
        "shot_id": shot.id,
        "model_version_id": model.id,
        "model_label": f"{model.provider}/{model.model_key} ({model.version_label})",
        "template_version": template_version,
        "shot_snapshot": record.shot_snapshot,
        "positive_prompt": positive_prompt,
        "negative_prompt": negative_prompt,
        "required_assets": required_assets,
        "suggested_parameters": suggested_params,
        "warnings": record.warnings,
        "verification_status": model.verification_status,
        "created_at": record.created_at.isoformat() if record.created_at else None,
        **extra,
    }
    return item, issues
