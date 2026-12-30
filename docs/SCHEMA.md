# CinePilot 数据契约与 JSON Schema 规范 v0.1

> 状态：拟实施。定义 API、数据库、前端共同遵守的字段、约束和示例。与 `API_SPEC.md` 同步。示例 UUID/时间/模型均为**演示值**，不代表真实模型能力。

## 1. 通用约定
- `id`：UUID（数据库可用 UUID 字符串）；API 中不可使用 `S001` 作为主键。`S001` 仅作为 UI 展示编号。
- `schema_version`：初版 `1.0.0`；导入时按版本执行迁移或拒绝。
- 时间：UTC RFC3339；镜头位置：整数毫秒 `start_ms`、`duration_ms`，避免浮点累计误差。
- 未知模型能力：`null` 或 `verification_status=unverified`，**不能用 `false` 表示未知**。
- 统一枚举：`project_type=music_video|advertisement|short_film`；`aspect_ratio=16:9|9:16|1:1`。
- 原始创作意图（Shot）与模型编译结果（CompiledPrompt）分开存储。

## 2. Project
```json
{
  "id":"550e8400-e29b-41d4-a716-446655440000",
  "name":"星空之约 MV",
  "project_type":"music_video",
  "aspect_ratio":"16:9",
  "target_duration_ms":30000,
  "language":"zh-CN",
  "status":"draft",
  "revision":1,
  "created_at":"2026-12-30T00:00:00Z",
  "updated_at":"2026-12-30T00:00:00Z"
}
```
约束：`name` 长度1～80；`target_duration_ms` 为1000～3600000；`revision>=1`。`revision` 用于镜头重排并发检查，需在 `DATABASE.md` 的 `projects` 表补充。

## 3. ScriptRevision
```json
{"id":"<uuid>","project_id":"<uuid>","revision_no":1,"input_type":"lyrics","content":"夜晚的城市……","created_at":"2026-12-30T00:00:00Z"}
```
`input_type=lyrics|script|advertisement|custom`；`content` 非空，建议上限100KB；同项目 `revision_no` 唯一。

## 4. Character 与 Scene
```json
{"id":"<uuid>","project_id":"<uuid>","name":"女主","description":"主角","appearance":{"hair":"black long hair"},"wardrobe":{"top":"white shirt"},"locked_fields":["appearance.hair","wardrobe.top"],"reference_asset_ids":[]}
```
```json
{"id":"<uuid>","project_id":"<uuid>","name":"山顶星空","location":"山顶","environment":{"weather":"clear","time":"night"},"lighting":{"style":"moonlit"},"locked_fields":["location"],"reference_asset_ids":[]}
```
角色与场景通过 ID 被镜头引用；删除被引用项时返回409或要求明确解除引用。

## 5. Shot（核心实体）
```json
{
  "id":"<uuid>",
  "project_id":"<uuid>",
  "scene_id":"<uuid>",
  "character_ids":["<uuid>"],
  "order_index":0,
  "start_ms":0,
  "duration_ms":5000,
  "shot_size":"wide",
  "camera_angle":"low_angle",
  "camera_motion":"slow_dolly_in",
  "action":"人物站在山顶抬头看向银河",
  "narrative_purpose":"建立孤独而梦幻的开场氛围",
  "director_notes":"服装必须与角色卡一致",
  "version":1,
  "created_at":"2026-12-30T00:00:00Z",
  "updated_at":"2026-12-30T00:00:00Z"
}
```
字段约束：`order_index>=0`、`start_ms>=0`、`duration_ms>0`（建议单镜头最大600000ms）、`version>=1`；`action` 非空。`scene_id` 可为 `null`；`character_ids` 可为空数组。

`shot_size` 建议枚举 `extreme_wide|wide|medium|close_up|extreme_close_up|custom`；`camera_angle` 建议 `eye_level|low_angle|high_angle|overhead|dutch|custom`；`camera_motion` 建议 `static|pan|tilt|dolly_in|dolly_out|tracking|handheld|custom`。为避免限制创作，正式实现可用“枚举 + custom_text”。

**时间线不变量**：按 `order_index` 排序；服务端检查重叠和空隙。用户可显式允许空隙，但必须返回警告。目标总时长与镜头合计不一致时提示，不自动裁剪。

## 6. ModelVersion 与能力注册表
```json
{
  "id":"<uuid>",
  "provider":"example_provider",
  "model_key":"example_video_model",
  "version_label":"example_version",
  "support_level":"prompt_export",
  "verification_status":"unverified",
  "verified_at":null,
  "documentation_url":null,
  "capabilities":{"text_to_video":null,"image_to_video":null,"first_frame":null,"last_frame":null,"reference_images":null,"native_audio":null},
  "constraints":{"durations_ms":null,"aspect_ratios":null,"resolutions":null}
}
```
这是虚构模型数据。`support_level=prompt_export|manual_workflow|api_generation|local_generation`；`verification_status=verified|partial|unverified|deprecated`。`durations_ms=null` 表示未知，不表示不限时长。每个已验证能力应有 `source_url`、`checked_at`、`notes` 证据记录。

## 7. CompatibilityIssue 与 CompiledPrompt
```json
{"severity":"warning","code":"CAPABILITY_UNKNOWN","field":"duration_ms","expected":null,"actual":5000,"explanation":"限制未验证","proposed_action":"核对官方资料"}
```
```json
{
  "shot_id":"<uuid>","model_version_id":"<uuid>","template_version":"v1",
  "shot_snapshot":{"action":"人物站在山顶抬头看向银河"},
  "positive_prompt":"Wide shot of a person looking at the stars.",
  "negative_prompt":null,
  "required_assets":[],"suggested_parameters":{},
  "warnings":["模型能力尚未验证"],"created_at":"2026-12-30T00:00:00Z"
}
```
编译产物应为不可变快照；修改镜头后重新编译，不覆盖历史版本。

## 8. Job
```json
{"id":"<uuid>","project_id":"<uuid>","job_type":"storyboard_generate","status":"queued","input_hash":"sha256:example","created_at":"2026-12-30T00:00:00Z","started_at":null,"finished_at":null,"error":null}
```
`status=queued|running|succeeded|failed|cancelled`；成功可附 `result`，失败附结构化 `error`。取消不保证第三方服务已停止计费，UI 应提示。

## 9. ExportBundle v1.0.0
```json
{
  "schema_version":"1.0.0",
  "exported_at":"2026-12-30T00:00:00Z",
  "project":{"id":"<uuid>","name":"星空之约 MV"},
  "script_revisions":[],
  "characters":[],
  "scenes":[],
  "shots":[],
  "compiled_prompts":[],
  "model_versions":[]
}
```
导出应保留模型版本、模板版本和验证状态，保证可追溯。导入时验证外键引用和版本兼容性，避免覆盖现有项目。

## 10. Pydantic 实现参考
```python
from enum import Enum
from uuid import UUID
from pydantic import BaseModel, Field, ConfigDict

class AspectRatio(str, Enum):
    wide = "16:9"
    vertical = "9:16"
    square = "1:1"

class ShotCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scene_id: UUID | None = None
    character_ids: list[UUID] = Field(default_factory=list)
    order_index: int = Field(ge=0)
    start_ms: int = Field(ge=0)
    duration_ms: int = Field(gt=0, le=600000)
    shot_size: str
    camera_angle: str
    camera_motion: str
    action: str = Field(min_length=1)
    narrative_purpose: str = ""
    director_notes: str = ""

class ShotPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)
    changes: dict
```
生产代码应进一步为 `ShotPatch.changes` 定义严格的字段白名单和类型，不允许客户端任意更新 `project_id/id/version` 等服务端管理字段。

## 11. 与现有文档的同步事项
1. `DATABASE.md`：为 `projects` 添加 `revision`；为 `characters/scenes` 的参考素材关系预留关联实现。
2. `ARCHITECTURE.md`：统一 API 前缀为 `/api/v1`；异步分镜接口采用 `/storyboard-jobs`。
3. `UI_DESIGN_v0.2.md`：原型的秒数输入应在 API 层转换为毫秒；前端展示编号不作为主键。
4. 模型注册表必须记录具体版本和证据；不得凭模型名称填入能力。

## 12. 验证与验收
- Shot 数据可以 Pydantic 解析并序列化，非法时长、缺失动作、未知字段被拒绝。
- 模型能力未知时返回 `null` + 警告，绝不默认为支持。
- `project_id/scene_id/character_ids` 引用必须同属项目。
- 镜头更新使用 `expected_version`，冲突返回409。
- 导出 JSON 含 `schema_version` 且能执行往返导入测试。
