# CinePilot API 接口规范 v0.1

> 状态：**本地版 API 规范**。模型注册表只向新选择流程展示常用 Wan 2.2、LTX、MiniMax H3 本地目标，以及 Gemini Omni、Kling 在线提示词适配。ComfyUI/tela 本地生成接口另见下文；Gemini Omni、Kling 不由 CinePilot 在本机执行。
>
> 当前实现补充约定：
> - `PUT /projects/{id}/shots/order` 支持可选 `recalculate_timeline`（默认 `true`，按新顺序紧凑重算 `start_ms`；设为 `false` 时保留原 `start_ms` 并在响应 `timeline_issues` 中报告重叠/空隙）。
> - 角色/场景更新若修改 `locked_fields` 中的字段，需显式传 `force: true`，否则返回 `409 LOCKED_FIELD_CONFLICT`；删除被引用角色/场景返回 `409 CHARACTER_IN_USE` / `SCENE_IN_USE`，传 `?force=true` 时解除引用后删除。
> - `GET /model-versions` 只返回策展列表中的常用模型。旧模型记录不会作为新目标展示；未知能力使用 `null` 并给出兼容性 warning。

## 1. 基础约定
- Base URL：`/api/v1`；HTTPS（正式部署）；JSON 请求/响应，UTF-8。
- ID：UUID 字符串；时间：UTC RFC3339；镜头时间：整数毫秒 `start_ms` / `duration_ms`。
- 分页：`limit` 默认20，最大100；`cursor` 游标；响应 `items,next_cursor`。
- 排序：镜头按 `order_index` 升序；修改顺序采用单次事务。
- 创建：`201 Created`；读取/修改：`200 OK`；删除：`204 No Content`；异步提交：`202 Accepted`。
- 失败：`400` 语法/业务参数、`401` 未认证、`403` 无权限、`404` 不存在、`409` 版本冲突、`413` 上传超限、`422` Schema校验失败、`429` 限流、`500` 内部错误、`503` 模型服务不可用。
- 正式部署使用登录态或 Bearer Token；本地单用户模式可暂时免登录，但不得暴露在公网。
- 写入请求携带 `X-Request-ID`（可选）；异步创建支持 `Idempotency-Key`（建议）。

### 角色与场景视觉资产接口
- `GET /assets/{character|scene}/{asset_id}/images`：读取卡片下的概念图候选和确认状态。
- `POST /assets/{character|scene}/{asset_id}/images`：以 multipart 上传 PNG/JPG/WEBP 候选图，可附带生图提示词。
- `POST /assets/{character|scene}/{asset_id}/images/generate`：将本地 ComfyUI 生图工作流提交到 GPU，响应 `202` 与任务 ID；`confirm_local_gpu=true` 必填。默认使用 Z-Image-Turbo INT8 8 步工作流；在本地引擎设置里选定 API 格式的工作流后，CinePilot 会填入提示词、画幅和随机种子。
- `GET /settings/local-engines`、`PUT /settings/local-engines`、`POST /settings/local-engines/scan`：读取/保存 ComfyUI 与 tela 目录设置，并扫描工作流、模型和可执行文件。
- `GET /tela/update/check`：对比已安装版本与 tela 官方最新 Release；`POST /tela/update`（需 `{"confirm":true}`）启动后台下载、SHA-256 校验和程序更新；`GET /tela/update/{job_id}` 查询进度。
- `GET /asset-image-jobs/{job_id}`：读取生图状态，完成时返回已保存的候选图片。
- `POST /asset-images/{image_id}/confirm`：确认图片，并将其复制为所有关联镜头的参考图；不会占用或替换首帧/尾帧槽位。每镜头参考图达到上限时在响应中报告跳过数。
- `GET /asset-images/{image_id}/file`：读取图片文件；`DELETE /asset-images/{image_id}`：删除资产库候选记录。
- 错误格式：
```json
{"error":{"code":"SHOT_VERSION_CONFLICT","message":"镜头已被其他修改更新","details":{"current_version":3},"request_id":"req-123"}}
```

## 2. API 一览
| 方法 | 路径 | 功能 | 阶段 |
|---|---|---|---|
| GET | `/health` | 健康检查 | M1 |
| POST | `/projects` | 创建项目 | M2 |
| GET | `/projects` | 项目列表 | M2 |
| GET | `/projects/{project_id}` | 项目详情 | M2 |
| PATCH | `/projects/{project_id}` | 修改项目 | M2 |
| DELETE | `/projects/{project_id}` | 删除项目 | M2 |
| POST | `/projects/{project_id}/scripts` | 保存剧本新修订 | M2 |
| GET | `/projects/{project_id}/scripts/latest` | 获取最新剧本 | M2 |
| POST | `/projects/{project_id}/storyboard-jobs` | 异步生成分镜草稿 | M2 |
| GET | `/jobs/{job_id}` | 查询生成任务 | M2 |
| POST | `/jobs/{job_id}/cancel` | 取消任务 | M2 |
| GET | `/projects/{project_id}/shots` | 列出镜头 | M2 |
| POST | `/projects/{project_id}/shots` | 创建镜头 | M2 |
| PATCH | `/shots/{shot_id}` | 更新镜头（乐观锁） | M2 |
| DELETE | `/shots/{shot_id}` | 删除镜头 | M2 |
| PUT | `/projects/{project_id}/shots/order` | 重排镜头 | M2 |
| GET/POST | `/projects/{project_id}/characters` | 列出/创建角色 | M3 |
| GET/PATCH/DELETE | `/characters/{character_id}` | 角色详情/修改/删除 | M3 |
| GET/POST | `/projects/{project_id}/scenes` | 列出/创建场景 | M3 |
| GET/PATCH/DELETE | `/scenes/{scene_id}` | 场景详情/修改/删除 | M3 |
| POST | `/projects/{project_id}/consistency/check` | 一致性检查 | M3 |
| GET | `/model-versions` | 模型版本注册表 | M4 |
| GET | `/model-versions/{id}` | 能力、来源与验证状态 | M4 |
| POST | `/compatibility/check` | 目标模型兼容性校验 | M4 |
| POST | `/prompts/compile` | 生成模型专用提示词 | M4 |
| GET | `/projects/{project_id}/export` | 导出项目制作包 | M5 |

> 后续 API / ComfyUI 生成任务属于 P2 扩展，不在本规范 MVP 的对外能力承诺内。

## 3. 关键接口契约
### 3.1 创建项目
`POST /api/v1/projects`
```json
{"name":"星空之约 MV","project_type":"music_video","aspect_ratio":"16:9","target_duration_ms":30000,"language":"zh-CN"}
```
`201`：
```json
{"id":"550e8400-e29b-41d4-a716-446655440000","name":"星空之约 MV","project_type":"music_video","aspect_ratio":"16:9","target_duration_ms":30000,"language":"zh-CN","status":"draft","created_at":"2026-12-30T00:00:00Z","updated_at":"2026-12-30T00:00:00Z"}
```
约束：名称1～80字符；时长1000～3600000ms；画幅首版 `16:9/9:16/1:1`。

### 3.2 保存剧本
`POST /api/v1/projects/{project_id}/scripts`
```json
{"input_type":"lyrics","content":"夜晚的城市，女孩走在雨中。\n她停下脚步，抬头望向天空。"}
```
`201`：`{"id":"<uuid>","project_id":"<uuid>","revision_no":2,"created_at":"2026-12-30T00:00:00Z"}`。服务端递增 `revision_no`；旧版本不可覆盖。

### 3.3 异步分镜生成
`POST /api/v1/projects/{project_id}/storyboard-jobs`
```json
{"script_revision_id":"<uuid>","strategy":"story_scene_shot","target_shot_count":12,"preserve_existing":true}
```
`202`：`{"job_id":"<uuid>","status":"queued"}`。
- `preserve_existing=true`：生成草稿而不直接替换当前镜头；用户确认后才能导入。
- AI 响应必须通过 SCHEMA 校验；不合规时任务失败且原镜头保持不变。
- `GET /jobs/{id}` 返回 `status: queued|running|succeeded|failed|cancelled`，`result` 仅成功时出现，`error` 仅失败时出现。
- 同一 `Idempotency-Key` 与相同请求体重复提交返回同一任务；键相同但请求体不同返回409。

### 3.4 更新镜头
`PATCH /api/v1/shots/{shot_id}`
```json
{"expected_version":2,"changes":{"duration_ms":5000,"shot_size":"wide","camera_angle":"low_angle","camera_motion":"slow_dolly_in","action":"人物抬头看向星空"}}
```
`200` 返回更新后的完整 `Shot`，其中 `version=3`。版本不匹配返回 `409 SHOT_VERSION_CONFLICT`，**不得静默覆盖**。

### 3.5 镜头重排
`PUT /api/v1/projects/{project_id}/shots/order`
```json
{"shot_ids":["<shot-uuid-1>","<shot-uuid-2>"],"expected_project_revision":4}
```
服务端校验列表包含项目全部现存镜头且不重复，原子更新 `order_index`，返回新 `project_revision`。注意项目修订号是 API 所需并发字段，数据库实现需在 `projects` 中增加 `revision INTEGER DEFAULT 1`（详见 SCHEMA）。

### 3.6 模型兼容性检查
`POST /api/v1/compatibility/check`
```json
{"shot_ids":["<shot-uuid-1>"],"model_version_ids":["<model-version-uuid-1>"]}
```
`200`：
```json
{"results":[{"shot_id":"<shot-uuid-1>","model_version_id":"<model-version-uuid-1>","verification_status":"unverified","issues":[{"severity":"warning","code":"CAPABILITY_UNKNOWN","field":"duration_ms","expected":null,"actual":5000,"explanation":"该版本时长限制尚未核实","proposed_action":"核对官方文档后再生成"}]}]}
```
未知能力只能返回 `unknown/warning`，不能擅自判断支持或不支持。

### 3.7 编译提示词
`POST /api/v1/prompts/compile`
```json
{"shot_ids":["<shot-uuid-1>"],"model_version_ids":["<model-version-uuid-1>"],"include_compatibility":true}
```
`200`：
```json
{"items":[{"shot_id":"<shot-uuid-1>","model_version_id":"<model-version-uuid-1>","template_version":"v1","positive_prompt":"Wide shot of a person looking up at a starry sky, slow dolly in.","negative_prompt":null,"required_assets":[],"suggested_parameters":{},"warnings":["模型版本能力尚未验证"],"verification_status":"unverified"}]}
```
编译不改变原始镜头。真实模型专用适配器只在对应版本的能力已验证后启用；否则只能返回通用草稿并明确标记。

### 3.8 导出
`GET /api/v1/projects/{project_id}/export?format=json|csv|md&include_prompts=true`
- `200` 返回附件流，`Content-Disposition: attachment`。
- JSON 含 `schema_version`、项目、剧本修订、角色、场景、镜头和已编译提示词快照。
- CSV 为一镜头一行；UTF-8 BOM；防范电子表格公式注入（以 `= + - @` 开头的用户文本需安全转义）。
- Markdown 包含模型版本与验证状态。

## 4. 安全与约束
- 用户只能访问自己的项目及关联资源；所有嵌套资源校验 `project_id` 一致性。
- 不能在日志、导出中包含 API 密钥；第三方凭据由后端安全管理。
- 限制剧本请求体大小（初版建议<=100KB）、镜头批量上限（建议<=100）。
- 异步生成调用设置超时、重试上限、费用预算与取消入口。
- 前端应区分 `pending / saved / error / conflict`；保存失败时保留本地编辑。

## 5. 契约测试清单
- 创建、列表、读取、更新、删除项目。
- 版本冲突409、未知资源404、错误字段422。
- 生成失败时原镜头不变；任务重复提交幂等。
- 重排镜头时重复ID、跨项目ID被拒绝。
- 未验证模型能力显示警告。
- JSON导出符合 SCHEMA；CSV 可正确打开中文且避免公式注入。

- P2 安全扩展：`POST /api/v1/generation/preview` 仅做离线 dry-run 请求预览（不发送网络请求、不写编译历史）；应用内试用反馈：`POST/GET /api/v1/feedback` 与 `GET /api/v1/feedback/export`。

## 5. 本地 ComfyUI 扩展接口（`/api/v1/comfyui`，F012 已实现）
- `GET /comfyui/status`：健康检查（`/system_stats` + `/queue`），离线时返回 `online: false` 与中文提示而不报错。
- `GET /comfyui/local-workflows?directory=...`：只读列出本地目录 `.json` 文件供一键导入。
- `POST /comfyui/workflows/import-local-file`（`{file_path, model_family, name?}`）与 `POST /comfyui/templates/import`（`{name, model_family, workflow, slot_mapping?}`）：导入画布或 API JSON，自动转 API 格式、探测槽位并返回 `slots` / `auto_mapping` / `cloud_risk_nodes`。
- `GET /comfyui/templates`、`GET/PATCH/DELETE /comfyui/templates/{id}`：模板查询、更新槽位映射、删除模板（删除模板不影响既有任务记录，`template_id` 置空）。
- `POST /comfyui/preview`：离线预览映射后的参数，不提交任务。
- `POST /comfyui/jobs`：提交生成（强制要求 `confirm_local_gpu: true`；含云端计费节点时还需 `confirm_cloud_risk: true`，否则 409 `CLOUD_NODE_RISK`）。
- `GET /comfyui/jobs`、`GET /comfyui/jobs/{id}`：查询任务与轮询同步状态（完成时自动下载结果到 `COMFYUI_OUTPUT_DIR/<project_id>/<job_id>/`）。
- `POST /comfyui/jobs/{id}/cancel`：取消队列项并中断执行；`GET /comfyui/jobs/{id}/files/{filename}`：本地结果文件下载/播放（basename 白名单防路径穿越）。
- `GET /comfyui/server/installations`：列出自动探测到的本机 ComfyUI 安装目录、Python 解释器、插件数量与默认启动计划。
- `POST /comfyui/server/start`（`{comfyui_base_url?, install_dir?, extra_args?, timeout_s?}`）：在后台无界面拉起本地 ComfyUI（带 `--disable-auto-launch`、隐藏控制台窗口、日志写入本地文件），并轮询 `/system_stats` 直到在线或超时。若目标地址已有外部 ComfyUI 在运行则直接复用。
- `POST /comfyui/server/stop`（`{comfyui_base_url?, pid?}`）：**仅停止由当前 CinePilot 实例拉起的后台 ComfyUI 进程**（非托管 PID 或外部进程返回 409 `COMFYUI_NOT_MANAGED`）。
- `GET /comfyui/server/logs?comfyui_base_url=...`：返回 CinePilot 托管后台进程的日志尾部内容。
- `GET /comfyui/status` 返回中新增 `source`（`cinepilot_managed` / `external` / `offline`）与 `managed_pid`。
- `POST /comfyui/preflight`（`{template_id, shot_id?, overrides?, comfyui_base_url?}`）：预检模板对真实 `/object_info` 的适配性（缺失节点类型、不在可选列表中的模型/图片文件名、云端计费节点），不提交任何任务。
- `POST /comfyui/upload-image`（`{file_path, comfyui_base_url?}`）：把本机 PNG/JPG/WEBP 图片上传到 ComfyUI `/upload/image`（`subfolder=cinepilot`），返回 `image_ref` 供提交时通过 `overrides.input_image` 注入到 `input_image` 槽位。
- `GET /comfyui/presets` 与 `POST /comfyui/presets/{preset_key}/install?comfyui_base_url=...`：列出并一键安装内置预设模板（如 `ltx25_t2v`：基于本机 LTX-2.5 原生权重、8n+1 帧网格与音视频同步）。

## 6. 本地 MV 成片合成接口（`/api/v1`，纯本地 ffmpeg）
- `GET /projects/{project_id}/mv/plan`：返回每个镜头的字幕文本、时长与是否已关联到本地生成成功的视频文件（自动匹配 `tela_jobs` 与 `comfy_jobs` 中该镜头最新的成功结果），以及就绪数、缺失镜头列表与预计总时长。
- `POST /projects/{project_id}/mv/render`（202，`{width?, height?, burn_subtitles?, use_score?}`，默认 `1280×720`）：异步后台合成完整 MP4（统一画幅与时长、xfade 交叉转场、片头片尾淡入淡出、中文 SRT 字幕烧录、本地五声音阶合成配乐）。无任何镜头素材就绪时返回 `409 MV_NO_SHOTS_READY`。
- `GET /mv/renders/{task_id}`：查询合成任务状态、百分比进度、错误信息与成片下载地址 `download_url`。
- `GET /projects/{project_id}/mv/renders`：列出该项目本次后端进程内的合成任务记录。
- `GET /mv/renders/{task_id}/files/{filename}`：下载/流式播放合成好的 MP4（防路径穿越校验）。

## 7. 分镜大模型（LLM）配置接口（`/api/v1/settings/llm`）
- `GET /settings/llm`：返回当前生效的分镜 LLM 配置掩码视图 `{provider, base_url, model, timeout_s, api_key_configured, api_key_hint}`，绝不返回明文 API Key。
- `PUT /settings/llm`（`{provider: "mock"|"openai_compatible", base_url?, model?, api_key?, clear_api_key?, timeout_s?}`）：保存到本机 `backend/data/llm_config.json`（原子替换）。`api_key` 为空且 `clear_api_key=false` 时沿用旧 Key；`openai_compatible` 缺 `base_url` 或 `model` 返回 422；无 Key 时自动填本地占位 `"ollama"`。保存操作本身不发网络请求。
- `POST /settings/llm/test`（`{provider, base_url?, model?, api_key?}`）：仅在用户显式点击「测试连接」时，向目标接口发送一条最小 JSON 测试提示词，返回 `{ok, latency_s, preview?, message?}`；失败原因经过 API Key 脱敏。

## 8. 分镜草稿自动建卡（角色 / 场景）
- 草稿结构新增 `characters: [{name, description, appearance_en, wardrobe_en}]`，`scenes` 扩展为 `[{scene_label, name, location, summary, environment_en, lighting_en}]`。
- `POST /projects/{id}/storyboard-jobs` 新增可选 `auto_create_assets`（默认 `true`），`preserve_existing=false` 直接替换时自动建卡并绑定。
- `POST /jobs/{id}/apply?mode=append|replace&create_assets=true`：导入时自动建卡与绑定，响应新增 `assets: {created_characters, reused_characters, created_scenes, reused_scenes}`。
- `POST /jobs/{id}/assets`：给已导入的草稿补建缺失的角色/场景卡，并按相同动作文本关联已导入镜头（只补缺失关联，不改动已有卡），返回 `{bound_shot_count, assets}`。
- 英文设定存在 `Character.appearance.en` / `wardrobe.en`、`Scene.environment.en` / `lighting.en`，`POST /prompts/compile` 编译各模型提示词时自动注入。

## 9. GPU 显存协调与镜头成片素材查询
- `GET /gpu/status`：并发返回 `{tela: {online, vram_loaded, busy, ...}, comfyui: {...}}` 两个本地引擎的运行与显存驻留状态（带 0.6s TCP 快速预检）。
- `POST /gpu/free`（`{engine: "tela"|"comfyui"|"all"}`）：调用对应引擎自身的 `/free` 软释放显存（不杀任何进程）；若目标引擎正在执行任务返回 409 `GPU_ENGINE_BUSY`。
- `GET /projects/{id}/shot-media`：按镜头顺序返回 `{items: [{shot_id, status: "ready"|"stale"|"missing", video: {download_url, source, filename, stale, fingerprint_known}}], ready_count, stale_count}`。提交 tela 或 ComfyUI 任务时会在任务行记录 `shot_fingerprint`（Alembic `0008`），与当前镜头提示词/时长/参考图指纹不一致时 `stale=true`。

## 10. AI 编剧 / 作词接口
- `POST /script/assist`（`{mode: "generate"|"optimize", content_type: "lyrics"|"script"|"advertisement"|"custom", idea?, existing_text?, instruction?}`）：调用当前配置的大模型生成故事/歌词（按场次与对话组织或带 `[主歌]/[副歌]` 段落标签）或按指令润色现有文本。返回 `{ok, title, text, summary, used_llm, note}`。未配置外部大模型（mock 模式）时返回明确标注的离线模板骨架，且不改动 `existing_text`；大模型调用失败时返回 `ok: false` 且不返回伪造文本。

## 11. 支持与服务（`/api/v1/support`）
- `GET /support`：返回可选的支持服务联系邮箱 `{support_email}`，不返回设备标识或商业授权状态。
- 支持工单在前端本机生成并由用户检查、手动发送；API 不接收工单内容、不传输项目数据。服务入口说明见 `docs/SUPPORT_SERVICES.md`。
