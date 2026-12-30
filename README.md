# CinePilot 全栈工程 v0.3.1（MIT 开源）

React + TypeScript + Vite / FastAPI + SQLAlchemy + Alembic + SQLite。**当前已实现**：项目 CRUD、剧本修订版本、LLM 分层分镜生成（默认本地零费用 Mock Provider + OpenAI 兼容 HTTP Provider 接口）、异步 storyboard-jobs（幂等键、取消、确认导入、失败不覆盖原稿）、镜头 CRUD / 乐观锁 / 原子重排 / 历史版本恢复（F011）、角色与场景卡（锁定属性、引用保护）、规则型一致性检查、模型注册表（含官方文档核实的 Gemini Omni 1.2 Flash 与 Seedance 2.0 专用适配器 + 能力证据记录 + 虚构测试模型 + 已停服 Veo 3.1 Preview 标注）、兼容性检查与提示词编译快照、JSON/CSV/Markdown 导出与 JSON 往返导入、统一错误对象与请求 ID、可选 Bearer Token 鉴权 / 限流 / 请求体上限、SQLite 在线备份恢复工具。

**仍为后续任务**：更多第三方模型版本核实接入（需可公开访问的官方文档）、视频生成实际执行 API（P2）、多用户权限隔离与托管部署。

## Windows PowerShell 本地运行

打开两个 PowerShell 终端。**终端A**：
```powershell
cd cinepilot\backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
alembic upgrade head
python -m uvicorn app.main:app --reload --port 8000
```
如果 PowerShell 阻止激活，可直接执行 `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`，再用 `.\.venv\Scripts\python.exe -m alembic upgrade head`（如果 Alembic 模块命令不可用，运行 `.\.venv\Scripts\alembic.exe upgrade head`）。

**终端B**：
```powershell
cd cinepilot\frontend
npm install
npm run dev
```
访问 `http://localhost:5173`，API 文档 `http://localhost:8000/docs`。

## Ubuntu/Linux 本地运行
```bash
cd cinepilot/backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```
另一个终端：
```bash
cd cinepilot/frontend
npm install
npm run dev
```

## Docker Compose
在 `cinepilot` 根目录：
```bash
docker compose up --build
```
访问 `http://localhost:5173`。Docker 方式采用独立数据卷持久化 SQLite 数据。

## 测试
后端（激活虚拟环境后）：
```bash
cd cinepilot/backend
pytest -q          # 28 passed（含 LLM/幂等/20镜头E2E/迁移/备份演练）
```
前端测试、类型检查与构建：
```bash
cd cinepilot/frontend
npm ci
npm test          # Vitest 组件/单元测试（6 passed）
npm run build     # tsc -b && vite build
```
后端静态检查与依赖安全扫描：
```bash
cd cinepilot/backend
ruff check app tests
# Python 依赖审计（可选）：pip install pip-audit && pip-audit -r requirements.txt
```
CI 配置位于 `.github/workflows/ci.yml`（后端 ruff+pytest，前端 build+vitest+npm audit）

## 文件结构
- `backend/app/api/routes.py`：REST API（前缀 `/api/v1`）
- `backend/app/api/errors.py`：统一错误对象 `{error:{code,message,details,request_id}}` 与 `X-Request-ID`
- `backend/app/services/`：`storyboard.py`（引用/时间线/重排/版本快照）、`planner.py`（LLM 分层规划与 Schema 校验）、`bible.py`（锁定属性/一致性规则）、`model_registry.py`（模型注册表/兼容性/编译分派）、`exporting.py`（导出与导入）、`backup.py`（SQLite 在线备份恢复）
- `backend/app/adapters/`：`llm.py`（Mock 与 OpenAI 兼容 Provider，超时重试与密钥脱敏）、`video_models.py`（Gemini Omni 1.2 Flash 与 Seedance 2.0 提示词适配器）
- `backend/scripts/db_backup.py`：数据库备份/校验/恢复命令行工具
- `backend/app/db/models.py`：SQLAlchemy 数据表
- `backend/app/schemas/project.py`：Pydantic 数据验证
- `backend/alembic/versions/0001_initial.py`、`0002_story_bible_and_compiler.py`、`0003_jobs_revisions_evidence.py`：数据库迁移
- `frontend/src/App.tsx`：六页面 React UI；`frontend/src/main.tsx`：入口；`frontend/src/App.test.tsx`：Vitest 测试
- `docs/`：需求、架构与数据契约

## 已实现接口（Base URL `/api/v1`）
- 健康检查：`GET /health`
- 项目：`POST/GET /projects`、`GET/PATCH/DELETE /projects/{id}`、`POST /projects/import`
- 剧本：`POST /projects/{id}/scripts`、`GET /projects/{id}/scripts`、`GET /projects/{id}/scripts/latest`
- 镜头：`GET/POST /projects/{id}/shots`、`PATCH/DELETE /shots/{id}`、`PUT /projects/{id}/shots/order`（默认按新顺序紧凑重算 `start_ms`，传 `recalculate_timeline=false` 可保留原开始时间）
- 角色/场景：`GET/POST /projects/{id}/characters`、`GET/PATCH/DELETE /characters/{id}`，场景同理；锁定字段修改需 `force: true`；被引用项删除需 `?force=true` 解除引用
- 一致性：`POST /projects/{id}/consistency/check`
- 模型与编译：`GET /model-versions`、`GET /model-versions/{id}`、`POST /compatibility/check`、`POST /prompts/compile`、`GET /projects/{id}/compiled-prompts`
- 导出/导入：`GET /projects/{id}/export?format=json|csv|md&include_prompts=true`、`POST /projects/import?include_prompts=true`（默认 false 仅导入项目/剧本/角色/场景/镜头；传 true 连同编译提示词快照一起还原到新项目）
- 分镜生成任务：`POST /projects/{id}/storyboard-jobs`（支持 `Idempotency-Key` 请求头；默认 `preserve_existing=true` 只返回草稿）、`GET /jobs/{id}`、`GET /projects/{id}/jobs`、`POST /jobs/{id}/cancel`、`POST /jobs/{id}/run`（手动执行排队任务）、`POST /jobs/{id}/apply?mode=append|replace`（用户确认导入草稿）
- 镜头版本历史：`GET /shots/{id}/revisions`、`POST /shots/{id}/revisions/{revision_no}/restore`（带 `expected_version` 乐观锁，恢复生成新的递增版本号，不覆写历史）
- 能力证据：`GET/POST /model-versions/{id}/evidence`

## LLM 配置与费用边界（含界面一键配置与复杂剧本理解）
- **界面一键配置（推荐）**：在「AI 导演 / 剧本」页顶部展开「🧠 分镜大模型（LLM）引擎」，可选快捷预设：
  - **本地免费离线分镜（默认 `mock`）**：不发起任何网络请求、零费用。内置两套本地引擎：`mv_storyboard.py`（MV 歌词/意境画面拆解）与 `script_storyboard.py`（剧情/对话/动作剧本：识别「第X场 / 内景 / 外景」及简短地点标题切场；识别「林晚：…」「陈默低声说：…」「林晚追出门外：“…”」等台词并自动剥离说话副词；按「定场全景 → 过肩中景/近景正反打 → 细节特写 → 双人沉默收束」输出镜头；动作句按常见动词映射成具体英文动作短语）。所有镜头 `visual_prompt`（写入 `director_notes` 供视频生成使用）只含英文视觉描述与角色代称，**不含中文台词和角色汉字**（避免视频模型把文字渲染进画面），中文台词只保留在 `action` 与 `narrative_purpose` 中供阅读与配音参考。
  - **本地 Ollama（免费）**：默认填好 `http://127.0.0.1:11434/v1` 与 `qwen2.5:7b-instruct`（只需本机先 `ollama run qwen2.5:7b-instruct` 拉取并运行模型，API Key 可留空）。
  - **本地 LM Studio（免费）**：默认 `http://127.0.0.1:1234/v1`，模型名填 LM Studio 中已加载的模型名。
  - **云端 DeepSeek / 火山方舟（豆包）/ 自定义 OpenAI 兼容接口**：填入你自己的 `base_url`、模型名与 API Key。
- **配置持久化与密钥安全**：界面保存的配置写入本机 `backend/data/llm_config.json`（`data/` 已 gitignore，不入库、不进 git），优先于环境变量生效；读取接口只返回掩码（如 `sk-…1234`）与是否已配置，绝不回传明文 Key。日志与错误信息均会对 API Key 做脱敏。
- **OpenAI 兼容客户端兼容性与费用边界**：客户端请求带 `response_format: {"type": "json_object"}` 提高 JSON 命中率；若本地服务不支持该参数返回 HTTP 400（报文含 `response_format` / `json_object` / `grammar`），会自动降级去掉该字段重试一次。启用外部 LLM 后分镜生成会向该端点发送剧本与项目 Bible 上下文（可能产生第三方 API 费用，请自行确认额度）。「测试连接」按钮只在用户主动点击时发送一条极简测试请求，保存配置本身不联网。
- **导演级 System Prompt 与项目设定注入**：`SYSTEM_PROMPT` 内置电影语法规则（动作三拍拆解、正反打与 180° 轴线、景别避免跳切、各景别建议时长、台词与视觉提示分离）；生成时自动注入项目「视觉圣经」上下文（画幅、项目类型、角色外貌/服装/锁定字段、场景地点/光线设定），要求大模型严格保持角色外貌一致；返回结果中 `character_names` 与 `scene_label` 会自动匹配绑定到项目已有的 `Character` / `Scene` 卡片（只匹配已有卡，绝不批量制造重复卡片）。
- **根据剧本自动建角色卡与场景卡**：大模型（或本地离线分镜器）在草稿里同时输出 `characters`（中文人设 + 英文 `appearance_en` / `wardrobe_en`）与 `scenes`（中文名/地点/氛围 + 英文 `environment_en` / `lighting_en`）。「生成并替换分镜」或「追加/替换导入草稿」时自动建卡并关联镜头：同名已有卡直接复用（不改动、不重复建），英文设定存进卡片的 `en` 字段。已经导入过、当时没建卡的草稿，可在「最近生成任务」里点「补建角色与场景」补救（按动作文本匹配已导入镜头，只补缺失的关联）。「角色与场景」页可随时「编辑英文设定」。
- **按所选模型编译英文视频提示词**：「模型适配」页编译时，每个模型都输出纯英文提示词，统一由「镜头英文视觉提示 + 角色卡英文外观服装 + 场景卡英文环境光线」组装，再按各模型的结构与限制调整：Gemini Omni（自然段落 + 原生音频说明）、Seedance 2.0（主体/动作/场景/运镜）、Runway Gen-4.5（运镜前置，限 1000 字符）、Kling 3.0（限 2500 字符）、本地 LTX-2.3/2.5（≤220 词单段落 + 负向提示词 + 8n+1 帧数与分辨率建议）、本地 MiniMax H3（ComfyUI / tela，17k+5 帧与原生画布）。镜头缺英文视觉提示、角色缺英文外观时会给出 `PROMPT_NOT_ENGLISH` / `CHARACTER_NO_ENGLISH` 警告。ComfyUI 默认提示词和 tela H3 六段式模板也用同一套英文设定（tela 面板只在你手动改过提示词时才覆盖后端编译结果）。
- **失败保护与时间线连续**：分镜生成先校验 JSON Schema 再落库，畸形 JSON / 超时会按 `LLM_MAX_RETRIES` 自动重试，最终失败仅把任务标记为 `failed` 并返回结构化错误，**绝不覆盖项目原有分镜**；导入草稿（追加/替换）时 `start_ms` 统一按前序镜头结束时间连续累加。

## 分镜编辑器参考图与「不再提醒」
- **参考图前移到分镜编辑器**：打开「分镜编辑器」，选中任意镜头，在镜头预览下方「🖼 镜头参考图」面板可直接上传一张或多张图片（支持点选多选、拖拽，或粘贴本机路径导入；支持 PNG / JPG / WEBP，单张 ≤25MB，每镜头最多 9 张）。
- **角色与排序**：每张图可设为「参考图 / 首帧 / 尾帧」、用 ← → 调整顺序（拖动或点击卡片可放大预览）。首帧和尾帧每个镜头各至多一张，新设首帧会自动把旧首帧降为参考图。
- **出片与编译时自动使用**：
  - **本地 tela H3（默认「自动」模式）**：按分镜编辑器里挂的参考图角色自动选模式——有「首帧」或「尾帧」时走 **首尾帧 FL2VA**（通过 tela 原生 `first_frame` / `last_frame` 参数锁定视频第一帧与最后一帧，实测最后一帧与参考图构图完全一致）；只有普通「参考图」时走 **Ref2VA**（风格/主体参考，不锁定首尾帧）；无参考图时走文生 T2VA。面板也支持手动指定 FL2VA / Ref2VA / T2VA；选 T2VA 且有参考图时会明确警告参考图不会使用。画面尺寸下拉直接绑定提交尺寸（选哪个即生效，无需再填覆盖尺寸）。
  - **本地 ComfyUI 图生视频**：模板映射了 `input_image` 槽位且未手动上传图片时，提交时自动把该镜头的「首帧」（没有则取第一张）上传到 ComfyUI 并填入首帧槽位。
  - **模型适配编译**：镜头参考图自动列入 `required_assets`（类型 `shot_reference_image`，含 `role`）；Seedance 同时有首帧和尾帧时自动切换为首尾帧模式，Gemini Omni 按 `reference_image_max_count` 提示参考图数量超限。
- **数据与清理**：元数据存表 `shot_reference_images`（Alembic `0007`），文件存 `backend/data/shot_refs/<项目>/<镜头>/`（gitignore，不入库）。删除参考图会同时删除文件；删除镜头、替换分镜、删除项目会自动清理对应磁盘文件并清理孤儿目录。删除镜头或替换分镜的确认弹窗会提示参考图一并删除。
- **提交本地视频「不再提醒」**：tela 与 ComfyUI 点「提交生成」时弹出确认框，勾选「**不再提醒**」并确认后，本机浏览器（localStorage）记住该选择，之后提交本地 GPU 任务不再弹窗；按钮旁出现「恢复提醒」可随时恢复。**安全红线：含云端计费节点的扣费风险确认不提供「不再提醒」，每次都必须单独确认。**
- **接口**：`GET /projects/{id}/reference-images`、`GET/POST /shots/{id}/reference-images`（POST 直接传图片原始字节，`filename`/`role` 用 query）、`POST /shots/{id}/reference-images/import-local`（`{file_path, role}`）、`PATCH/DELETE /reference-images/{ref_id}`、`GET /reference-images/{ref_id}/file`。

## 安全开关（默认本机单用户友好）
- 默认 `AUTH_ENABLED=false`（本机免登录，保持本地工作台开箱即用体验），`RATE_LIMIT_ENABLED=true`（默认 600 次/分钟，`/health` 不计入）。
- 若需对外暴露，请设置 `AUTH_ENABLED=true` 与高强度 `API_AUTH_TOKEN`；后端要求 `Authorization: Bearer <token>`。前端开发时可通过 `VITE_API_TOKEN` 环境变量传入。
- `MAX_BODY_BYTES` 默认 2MB 请求体上限（超出返回 413），剧本 Schema 额外限制 100KB。
- 前端若开启鉴权，开发环境启动时可设置 `$env:VITE_API_TOKEN="你的token"`。

## 数据备份与恢复（T505）
```powershell
cd backend
# 在线一致性备份到 backups/ 并自动校验完整性与外键
.\.venv\Scripts\python.exe scripts/db_backup.py backup --db cinepilot.db --dir backups
# 恢复到独立文件（绝不默认覆盖现有非空库；覆盖需加 --overwrite，且会先自动做安全备份）
.\.venv\Scripts\python.exe scripts/db_backup.py restore --file backups/cinepilot-xxx.db --target restored.db
```

## 模型注册表说明与当前边界
- **已核实真实模型版本（2026-12-30 核对官方公开文档，`partial`）**：
  - `google_gemini/gemini-omni-1.2-flash`（Gemini Omni 1.2 Flash）：官方文档 https://ai.google.dev/gemini-api/docs/omni ，时长 3~15 整秒（默认 10s）、画幅 16:9/9:16、分辨率 360p/720p/1080p/4k、首尾帧插值限 3~10s、参考图最多 6 张、原生音频。专用适配器输出 `response_format` 参数建议。
  - `volcengine_ark/doubao-seedance-2-0-260128`（Seedance 2.0）：官方文档 https://www.volcengine.com/docs/82379/1520757 ，时长 4~15 整秒（或 -1）、多画幅、480p~4k、首尾帧 `role=first_frame/last_frame` 与参考图（最多 9 张 `reference_image`）模式互斥、`generate_audio` 原生音频。专用适配器输出 Ark `content` / `duration` / `ratio` 参数建议。
  - `runway/gen4.5`：官方 OpenAPI https://docs.dev.runwayml.com/openapi.json 与接口页 https://docs.dev.runwayml.com/api/ （2026-12-30 核实）。文生视频必填 `model="gen4.5"`、`promptText`（1~1000 字符）、`duration`（整数 2~10 秒）、`ratio`（`1280:720` 或 `720:1280`，即 16:9/9:16），请求头需 `X-Runway-Version: 2024-11-06`。gen4.5 文生视频参数中无 `audio` 字段（native_audio=False）；图生视频细分能力尚未在适配器中展开故记 null。专用适配器输出 `ratio` / `duration` 参数建议。
  - `kling/kling-3.0`：官方文档（Playwright 渲染官方 SPA 核实）https://kling.ai/document-api/api/video/3-0-omni/text-to-video 与 https://kling.ai/document-api/api/video/3-0-omni/image-to-video （2026-12-30 核实）。接口路径 `/text-to-video/kling-3.0`（基地址 `https://api-singapore.klingai.com`），时长枚举 3~15 整秒，画幅 `16:9`/`9:16`/`1:1`，分辨率 `720p`/`1080p`/`4k`，音频 `native`/`off`，提示词上限 3072 字符（建议 ≤2500）。图生视频通过 `contents` 数组的 `type=first_frame` / `last_frame` 传入首帧/尾帧（仅尾帧不支持）；通用参考图直传参数未在该页确认，故 `reference_images=null`。专用适配器默认 `multi_shot=false` 以保持单镜头粒度，输出 `settings` 结构。
- **已停服模型记录**：
  - `veo-3.1-generate-preview` 按官方视频页公告（Preview 已于 2026-10-22 停服）标记为 `deprecated`。
  - `sora-2` 与 `sora-2-pro`（以及 `sora-2-2025-10-06` 等变体）在 OpenAI 官方 GitHub `openai-openapi` 仓库 `openapi.yaml` 中明确标注：`The Videos API and Sora models shut down on September 24, 2026`（2026-09-24 停服），且 `POST /videos` 带 `deprecated: true`（核实日期 2026-12-30，来源 https://github.com/openai/openai-openapi/blob/master/openapi.yaml ）。因此 Sora 记录为 `deprecated`，当前可用能力全部记 `null`（历史参数仅放在 `constraints.historical_*` 供追溯，绝不误导调用已停服接口）。
- **开源许可证**：MIT License（见根目录 `LICENSE`）。
- MVP 只承诺提示词导出与参数建议（`prompt_export`），不会自动调用上述平台的视频生成计费接口。
- 一致性检查为字段规则型检查，不承诺图像级一致性。
- 初始迁移 `0001` 使用 `Base.metadata.create_all` 骨架；`0002`、`0003` 使用显式 `op.create_table` / `batch_alter_table` 且幂等检查表/列。
- Vite API 代理目标由 `vite.config.ts` 默认指向 `http://127.0.0.1:8000`。


## 离线 Dry-run 请求预览（P2 安全扩展，不发起真实调用）
- 接口：`POST /api/v1/generation/preview`（请求体同 `/compatibility/check`：`{"shot_ids": [...], "model_version_ids": [...]}`）；前端模型适配页也有「预览 API 请求（Dry-run 不扣费）」按钮。
- **硬性边界**：仅在内存中构造目标平台的 HTTP 方法、URL、带占位符的 Header（如 `Bearer <RUNWAY_API_KEY_PLACEHOLDER>`）和 JSON Body，**绝不发起任何 HTTP/Socket 网络调用、绝不扣费、不写入 `compiled_prompts` 历史表**。响应固定带 `dry_run: true`、`executed: false`、`billable: false`。
- 未核实的模型或已停服模型（如 Sora 2、Veo 3.1 Preview）返回 `executable: false` 和 `block_reason`，不猜测请求结构。

## 用户试用包（T506）
项目已提供可直接发给外部试用者的全套材料：
- `docs/trial/TRIAL_GUIDE.md`：30～45 分钟任务脚本（含 20 句中文 MV 歌词测试素材）与四阶段操作指引。
- `docs/trial/FEEDBACK_FORM.md`：可复制的反馈问卷模板（含流程完成度表、产品关键问题、Bug 复现模板与 NPS 评分）。
- `.github/ISSUE_TEMPLATE/bug_report.md` 与 `model_capability_report.md`：GitHub Issue 反馈模板（模型纠错强制要求官方链接与原文摘录）。
- 应用内反馈入口：右上角「💬 反馈」弹窗（接口 `POST/GET /api/v1/feedback`）或「下载反馈汇总 (.md)」（`GET /api/v1/feedback/export`）。数据仅保存在本机数据库，不会自动外传。


## 在 tela 中使用 CinePilot（本地 MiniMax-H3 直连 · F013）

除 ComfyUI 外，CinePilot 现在可以直接对接 **[sfumato-ai/tela](https://github.com/sfumato-ai/tela)** 的本地 HTTP 服务（`tela serve`，OpenAI 风格异步视频接口），用 **MiniMax-H3 INT4 + AnyFlow 2.0 4 步蒸馏 LoRA** 生成带音频的视频，并自动下载回 CinePilot 关联到镜头。

### 前置条件（本机已就绪）
- 已安装 tela 0.5.26（`%LOCALAPPDATA%\tela\bin\tela.exe` 或 PATH 中的 `tela`）。
- 已准备 MiniMax-H3 INT4 权重（`D://tela//models`，或设置 `TELA_MODELS_DIR`）：
  - `diffusion_models/minimax-h3-fl2va-int4.safetensors`（文生视频 T2VA）
  - `diffusion_models/minimax-h3-ref2va-int4.safetensors`（参考图生视频 Ref2VA）
  - `text_encoders/qwen3vl_32b_minimax_h3_int4.safetensors`、`vae/minimax_h3_video_vae_int8_convrot.safetensors`、`vae/minimax_h3_audio_vae_fp32.safetensors`
  - `loras/anyflow2_h3_t2va_33b_4step_bf16.safetensors`、`loras/anyflow2_h3_ref2va_33b_4step_bf16.safetensors`
- API key：自动读取 `D://tela//serve//api.key` 或 `backend/data/tela_api.key`；都没有时首次后台启动会自动生成（也可用 `TELA_API_KEY` / `TELA_API_KEY_FILE` 指定）。

### 使用步骤（前端「🎞️ 本地 tela H3」页）
1. **服务状态**：默认 `http://127.0.0.1:8765`。没启动时点击 **「▶ 后台启动 tela serve（无窗口）」**——CinePilot 会在后台以隐藏窗口启动 `tela serve --start-free ...`（不占显存，权重在第一个任务到来时才懒加载，闲置 15 分钟自动卸载）。只有显示「CinePilot 后台进程」时才出现停止按钮，**绝不会杀掉外部自行启动的 tela 服务**。
2. **选择镜头与模式**：
   - **文生视频 T2VA**：`minimax-h3-fl2va-int4.safetensors` + AnyFlow2 T2VA LoRA；
   - **参考图生视频 Ref2VA**：`minimax-h3-ref2va-int4.safetensors` + AnyFlow2 Ref2VA LoRA，在「参考图路径」里填本机图片（每行一张，png/jpg/jpeg/webp，最多 3 张，自动追加 `:0.92mp`）。
   - 提示词默认取镜头动作描述，可手动修改；勾选「用 MiniMax-H3 官方六段式模板编译」（默认开）时后端会把镜头描述、角色卡、场景卡、景别/机位/运镜/导演备注拼成 `subject_definitions / summary / retention_analysis / detailed_description / overall_soundscape / non_diegetic_music` 六段式提示词。
3. **参数默认值**：尺寸按项目画幅（16:9→1312x736，9:16→736x1312，1:1→1024x1024，均满足 H3 的 32 倍数要求）；帧数按镜头时长 24fps、`17k+5` 网格换算（3s→73 帧、5s→124 帧），**低于 73 帧自动提升到 73 帧**（本机实测 5/22 帧会在 mp4 封装阶段报 ffmpeg broken pipe）；音频默认 `generate`（32kHz 立体声），可改 `none` 静音。
4. **运行前预检（不占 GPU）**：检查服务是否在线就绪、目标底模是否在 `/v1/models` 中、参考图文件是否存在、尺寸/帧数/种子/提示词是否合法。
5. **提交生成**：弹窗确认占用本机 GPU（3 秒 0.92MP 约 110~150 秒）后提交。若服务未启动且 `TELA_AUTO_START=true`，会自动在后台拉起再提交。
6. **进度与产物**：页面每 4 秒轮询 `GET /v1/videos/{id}` 显示进度百分比；完成后自动下载 mp4 到 `<tela输出目录>/<项目ID>/<任务ID>/`（默认本机为 `D:\tela\output\<项目ID>\<任务ID>`，也可用 `TELA_OUTPUT_DIR` 自定义），记录里可直接播放（`GET /api/v1/tela/jobs/{id}/files/{文件名}`），并清理 tela 远端任务记录。

### 接口清单（Base URL `/api/v1`）
- `GET /tela/status?tela_base_url=`：在线状态、GPU、显存、权重是否已加载、队列、可用底模、本机路径诊断
- `POST /tela/server/start` / `POST /tela/server/stop` / `GET /tela/server/logs`：后台启动（无窗口、`--start-free`、`--ram-budget`（默认 6gb，可配置 `TELA_RAM_BUDGET`））/ 停止托管进程 / 查看日志
- `POST /tela/preflight`：`{shot_id, overrides}` → 检查项列表、编译后的完整提示词、请求预览（绝不提交）
- `POST /tela/jobs`：`{shot_id, overrides, confirm_local_gpu: true}` → 201 任务记录（`confirm_local_gpu` 缺失返回 400）
- `GET /tela/jobs?project_id=&shot_id=`、`GET /tela/jobs/{id}`、`POST /tela/jobs/{id}/cancel`、`GET /tela/jobs/{id}/files/{filename}`

`overrides` 可传：`mode`（t2va/ref2va）、`prompt`（字面文本，覆盖镜头描述）、`use_h3_template`（false 关闭六段式模板）、`refs`（路径列表）、`size`、`frames`、`seed`、`audio`（generate/none）。

### 本机实测与边界
- RTX 3060 12GB（sm_86）/ 31.8GB 内存：T2VA 3 秒 `640x352`（小尺寸快速档，前端新增「快速尺寸档位」下拉可一键选入）实测约 40 秒；`736x1312` / `1312x736`（约 0.92MP 标清档）实测约 105~145 秒，峰值显存约 10.8GiB；Ref2VA 约 130~150 秒。
- `tela serve` 的 `--ram-budget`（默认 `6gb`，可通过 `.env` 中 `TELA_RAM_BUDGET` 修改）需按桌面程序占用调整：实测 32GB 内存在桌面应用较多时，`4gb` 在 `640x352` 等小尺寸可能触发服务端 `memory admission denied`（owned≈4.29GB 差约 5MB），而 `6gb` 在 `640x352 @ 73 帧` 下约 40 秒一次通过（产出 H.264 640×352 @24fps 73 帧 + AAC 音轨）；若后台大程序占满内存导致解码阶段报 `host RAM headroom` 不足，可调回 `4gb` 并关闭部分内存占用程序。服务带 `--start-free` 懒加载与 `--idle-unload-seconds 900` 闲置卸载。
- tela 不支持中断正在执行的 GPU 渲染：「取消跟踪」只停止 CinePilot 侧跟踪并尽力删除远端任务记录；要立刻释放显存可停止服务或调用 tela 的 `POST /free`。
- 模型注册表新增 `minimax_tela/minimax-h3-tela`（`support_level=local_generation`，附本机实测证据）；`first_frame`/`last_frame` 尚未在本机验证，保持 `null`。
- 离线 UI 验证可用 `python scripts/mock_tela_server.py --port 18765 --api-key test-key` 启动模拟 tela 服务。

## 开源许可证

本项目采用 [MIT License](LICENSE) 开源。


## 意境 / 歌词一键制作本地 MV（例如《呼伦贝尔大草原》）

CinePilot 现在支持从一段歌词意境或电影画面提示出发，在本机零云端扣费完成「分镜草稿 → 镜头视频生成 → MV 成片合成」全流程：

1. **意境分镜器自动读懂画面脚本**（离线本地算法，不调用付费 LLM）：
   - 当输入像「歌词意境 + 四层意境 + 用电影画面表达」这类资料时，自动跳过「一、歌词的四层意境」「整体情绪：辽阔 → 宁静 → …」等分析性标题与抽象总结句，**优先提取「用电影画面表达」章节中的具体画面句**（如「清晨，金色的阳光缓缓越过草原尽头」）。
   - 为每个镜头自动匹配景别、机位、运镜（如 `extreme_wide / low_angle / dolly_in`）和时长节奏，并生成**高质量英文电影感视觉提示词**（保存在镜头「导演备注」中）。
2. **本地模型默认吃英文视觉提示词**：
   - 在「本地 tela H3」和「本地 ComfyUI」页面选择镜头时，默认提示词会自动使用镜头导演备注中的英文视觉提示（可手动修改覆盖）；中文意境句保留在 `action` 字段作为 MV 字幕文本。
   - 「模型适配」页的提示词编译也会优先引用英文视觉提示，避免把大纲文字直接喂给视频模型。
3. **时间线不再错位重叠**：
   - 修复了「批量生成分镜 / 应用分镜草稿 / 插入新镜头」时 `start_ms = index * duration_ms` 导致时间重叠的缺陷，统一按前序镜头结束时间连续累加。
4. **一键合成 MV 成片（本地 ffmpeg）**：
   - 进入「导出中心」，顶部新增 **「🎬 本地 MV 成片合成」** 卡片，实时显示每个镜头是否已有生成完成的视频素材（tela 或 ComfyUI 自动汇总取最新）。
   - 点击 **「合成完整 MV 视频」** 即可在本地自动完成：统一缩放至 `1280×720`、按镜头时长调整片段时长、镜头间 `xfade` 淡入淡出叠化、片头/片尾黑场淡入淡出、微软雅黑中文意境字幕烧录，以及内置 Python 合成的五声音阶草原风纯音乐配乐（无版权风险，可勾选关闭）。
   - 合成在后台线程执行并显示百分比进度，完成后直接在页面内嵌播放器播放，文件保存在 `backend/data/mv_renders/<项目ID>/MV_<时间戳>.mp4`。

## 界面外观（明暗主题与字号）

- 页面右上角「外观」面板提供两个下拉选项（本机自动记忆，刷新或重开浏览器保持设置）：
  - **主题**：🌙 暗色模式 / ☀️ 浅色模式。
  - **字号**：小（85%）、紧凑（95%）、标准（100%）、大（110%）、特大（120%）、超大（130%），同步缩放正文、按钮、输入框与标题。

## 一键启动 CinePilot（Windows 桌面脚本）

- 用户桌面已放置 `启动CinePilot.bat`（同源脚本也收录在仓库 `scripts/start_cinepilot.bat`）。双击即可自动执行 `alembic upgrade head`、拉起后端 `:8000` 与前端 `:5173`（各自独立窗口），并在服务就绪后自动打开浏览器。
- 如果服务已在运行，重复双击脚本会直接复用原进程、只打开浏览器，不会重复启动占用端口。关闭弹出的两个服务窗口即可停止对应服务。

## 在 ComfyUI 中使用 CinePilot（本地自动跑生成 · F012）

CinePilot 现在可以把分镜直接提交给**你本机运行的 ComfyUI** 跑视频生成，并自动把生成的视频/图片下载回 CinePilot 关联到对应镜头。**只连本地/内网 ComfyUI（默认 `http://127.0.0.1:8188`），绝不自动提交、绝不静默调用云端计费节点。**

> **本机推荐路线分工（2026-12-30 起）**：**ComfyUI 跑 LTX-2.5**（使用你 `ComfyUI-Shared/models` 现有的 `ltx-2.5-22b-distilled` + `gemma4-12b` 权重，原生节点即可运行，无需第三方 LTXVideo 包）；**MiniMax H3 走本地 `tela` 服务**（见上一节「本地 tela H3」，因为 `D:\tela\models` 里的 INT4 权重是 tela 专用量化格式，ComfyUI 原生加载器不能读）。两条路线均已在 RTX 3060 12GB 上真实出片并内嵌预览验证通过。

### 第一步：让 ComfyUI 在后台运行（无需打开桌面窗口！）
ComfyUI 的后端本身就是纯 Python HTTP 服务，**完全可以不打开 ComfyUI Desktop 窗口、在后台无界面（Headless）运行**。CinePilot 内置了一键后台启动管理：

- **方式 A（推荐，一键后台拉起）**：在 CinePilot 左侧进入「🎬 本地 ComfyUI」，当显示 `○ 离线` 时，点击顶部紫色按钮 **「▶ 后台启动 ComfyUI（无窗口）」**。CinePilot 会自动完成：
  1. 自动探测本机 ComfyUI 安装（读取 `%APPDATA%/Comfy Desktop/installations.json` 和 `settings.json` 中的安装路径、共享模型目录与输入/输出目录；本机实测会自动选中插件更全的 `D:/Comfy-Desktop/ComfyUI-Installs/comfyui (2)/ComfyUI`，也可在页面下拉框切换另一个安装）。
  2. 用该安装自带的 Python 解释器（`ComfyUI/.venv/Scripts/python.exe main.py`）在隐藏控制台窗口下执行，并带上：
     - `--listen 127.0.0.1 --port 8188 --disable-auto-launch`（不弹控制台窗口、不自动打开浏览器）
     - `--user-directory <ComfyUI/user>`、`--extra-model-paths-config <instance-model-paths/*.yaml>`（Desktop 生成的共享模型配置，只读引用，绝不修改 Desktop 自身的配置文件）
     - `--input-directory` / `--output-directory`（指向 Desktop 的共享输入/输出目录）
  3. 后台轮询 `/system_stats` 直至服务就绪（默认最长等待 180 秒；首次加载插件约 40 秒左右），日志写入 `backend/data/logs/comfyui-headless-8188-*.log`，界面可点「查看后台日志」查看。
- **进程归属与安全边界**：
  - 状态栏会明确区分两种徽标：**「CinePilot 后台进程 (PID xxxx)」**（本次由 CinePilot 拉起的无头服务）和 **「外部已运行的 ComfyUI」**（你自己打开的 Desktop 或手动启动的服务）。
  - 如果 8188 已经有外部 ComfyUI 在运行，点后台启动会直接复用，不会重复启动第二个实例。
  - 只有显示「CinePilot 后台进程」时才会出现 **「■ 停止后台 ComfyUI」** 按钮；后端严格校验进程白名单，**绝不会杀掉你自己启动的 ComfyUI 进程**。
- **方式 B（命令行手动后台拉起，不用 CinePilot 托管也可）**：在终端运行（路径替换为你自己的安装目录）：

  ```bat
  "D:\Comfy-Desktop\ComfyUI-Installs\comfyui (2)\ComfyUI\.venv\Scripts\python.exe" "D:\Comfy-Desktop\ComfyUI-Installs\comfyui (2)\ComfyUI\main.py" --listen 127.0.0.1 --port 8188 --disable-auto-launch --user-directory "D:\Comfy-Desktop\ComfyUI-Installs\comfyui (2)\ComfyUI\user" --extra-model-paths-config "%APPDATA%\Comfy Desktop\instance-model-paths\inst-1790051627425.yaml" --input-directory "D:\Comfy-Desktop\ComfyUI-Shared\input" --output-directory "D:\Comfy-Desktop\ComfyUI-Shared\output"
  ```

- **自定义路径**：如果你的 ComfyUI 不在默认位置，可在 `.env` 中设置 `COMFYUI_INSTALL_DIR`、`COMFYUI_PYTHON_PATH`、`COMFYUI_EXTRA_MODEL_PATHS`（见 `.env.example`）。

### 第二步：导入你的工作流（画布 JSON 直接导，无需手动 Save API Format）
CinePilot 的连接器**同时支持 ComfyUI 普通画布格式（含 `nodes`/`links`）和 API 格式**——它会在后端自动解析连线、对齐 `widgets_values` 并转换成 ComfyUI 能执行的 API 格式。
1. 在「本地 ComfyUI」页面左侧，「ComfyUI 工作流目录」默认已填你的本机目录 `D:/Comfy-Desktop/工作流`，点击「列出目录文件」。
2. 找到你想用的工作流点「导入」：
   - **MiniMax H3**：例如 `video_minimax_h3_i2v_fast.json`（图生视频，`MiniMaxH3ImageToVideo` 节点）、`H3_Turbo_Stable_4V4A.json`（`MiniMaxH3AudioConditioningT8` 音频条件节点）、`video_h3_i2v_4in1_fast.json` 等。导入时会自动识别提示词 `prompt`、宽高、帧数 `length`（包括通过上游 `ComfyMathExpression`/`PrimitiveFloat` 连线的 `length`，CinePilot 注入时会自动断链写死为显式帧数值）、随机种子 `seed`。
   - **LTX-2.3**：例如 `ltx2.3.json`（`EmptyLTXVLatentVideo` 的 `width`/`height`/`length` 和 `CLIPTextEncode` 的 `text` 会自动映射）。
   - 也可以在「粘贴 JSON 文本」里粘贴你在 ComfyUI 里「Save (API Format)」导出的 JSON。
3. 导入后下方「③ 槽位映射与提交」会显示自动识别的映射。你可以在下拉里手动修改每个槽位对应哪个节点的哪个字段，改完点「保存映射设置」。

**关于帧数与时长换算：**
- `MiniMax H3`（模型系列选 `minimax_h3`）：按官方 Comfy 教程的 **24fps、17k+5 帧网格**自动把镜头毫秒数换算成帧数（例如 5 秒镜头自动换算为 **124 帧**，官方原生推荐画布 1344×768，训练区间约 124~362 帧）。
- `LTX-2.5`（模型系列选 `ltx25`）：按 **24fps、8n+1 帧网格**换算（3 秒 73 帧、4 秒 97 帧、5 秒 121 帧）。
- `LTX-2.3`（模型系列选 `ltx23`）：同样按 **24fps、8n+1 帧网格**换算（例如 5 秒换算为 **121 帧**），但注意你本机 `ltx2.3.json` 依赖的 LTX-2.3 专用权重与部分节点当前缺失。
- 你也可以在提交前手动填写「覆盖宽度 / 覆盖高度 / 覆盖帧数 length / 覆盖种子 seed」覆盖自动值。

**运行前预检（强烈建议每次提交前点一下）**：在「③ 槽位映射与提交」点击「🔍 运行前预检（查节点与模型文件）」，CinePilot 会对照真实 ComfyUI `/object_info` 检查所有节点类型是否已安装、模型/VAE/输入图片文件名是否在当前搜索目录的可选列表中。预检未通过时会把具体缺哪个节点、缺哪个模型文件逐条列出来（不消耗 GPU、绝不自动提交）。若工作流含 `LoadImage` 首帧图槽位，还可以在页面上直接输入本机一张图片路径上传到 ComfyUI `/upload/image`，提交时自动填入首帧。

### 第三步：一键安装 LTX-2.5 预设（推荐，无需找 JSON）
在「② 已导入的工作流模板」卡片顶部，点击紫色按钮 **「＋ LTX-2.5 本地文生视频」** 即可一键安装内置 LTX-2.5 预设模板：
- 全部采用 ComfyUI 原生节点（`UNETLoader` / `CLIPLoader(type=ltxv)` / `VAELoader` / `EmptyLTXVLatentVideo` / `LTXVEmptyLatentAudio` / `LTXVConcatAVLatent` / `LTXVConditioning` / `CFGGuider` / `SamplerCustomAdvanced` / `VAEDecodeTiled` / `LTXVAudioVAEDecode` / `CreateVideo` / `SaveVideo`），不依赖第三方 `ComfyUI-LTXVideo` 插件（你机器上该插件因 `kornia` 版本冲突未加载，不影响本预设）。
- 模型权重默认使用你本机已有的：`ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors`、`gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors`、`ltx-2.5-video-vae-bf16.safetensors`、`ltx-2.5-audio-vae-bf16.safetensors`。
- 帧数按 **8n+1 @ 24fps** 自动换算（例如 3 秒 → **73 帧**，4 秒 → **97 帧**，5 秒 → **121 帧**）；音频帧数 `frames_number` 会自动同步为相同帧数。
- 默认画布 `640×352` 适合 12GB 显存快速出片（3 秒 73 帧实测约 60 秒）；正式成片可手动填宽 1280 高 704（或官方标清 1280×720）并将镜头时长改为 4~5 秒。改完宽高/帧数后建议在界面「覆盖」框中填写，避免模型节点尺寸与显存预期不符。

### 第三步：选择镜头并提交生成
1. 先在 CinePilot 里打开一个项目，确认里面有镜头（没有可去「分镜编辑器」添加或 AI 生成）。
2. 在「④ 选择镜头并提交本地生成」选择目标镜头，下方预览将注入的正向提示词（默认取镜头 `action` 描述）。
3. 点击「提交到 ComfyUI 生成（本地）」，前端会弹出确认框提醒将占用本机 GPU。
4. **⚠️ 云端计费红线提示**：如果你的工作流里包含 `ComfyCloud*`、`MinimaxTextToVideoNode`、`MinimaxHailuo*`、`LtxApi*` 等**云端 API 节点**（调用它们会扣 Comfy 账户或厂商 API 余额，不是在本地免费跑！），CinePilot 会：
   - 在模板卡片和映射区显示红框警告；
   - 提交时弹出专门的高危扣费确认框（写明具体节点名）；
   - 后端强制校验，不确认时返回 `409 CLOUD_NODE_RISK` 拒绝提交。
   - 想纯本地免费跑，请在 ComfyUI 里使用原生开放权重节点（如 `MiniMaxH3ImageToVideo`、`MiniMaxH3*`、`EmptyLTXVLatentVideo`）而不是名字带 `Cloud` / `Api` 的节点。
5. 任务提交后页面每 4 秒自动轮询进度；生成完成后会自动把 mp4 / 图片从 ComfyUI 下载到本地目录 `data/comfyui_outputs/<项目ID>/<任务ID>/`（从 `backend/` 目录启动后端时即 `backend/data/comfyui_outputs/...`），并在「本地生成记录」里内嵌播放器直接播放、显示本地保存路径。支持中途「取消任务」（调用 ComfyUI `/queue` 删除与 `/interrupt`）。

### 本地模型注册表（local_generation）
- `minimax_local/minimax-h3` 与 `ltxv_local/ltx-2.3` 的 `support_level` 为 `local_generation`（区别于之前的 `prompt_export`），附官方 Comfy 教程 URL 证据。
- 不确定的能力参数仍为 `null`；LTX-2.3 的 `reference_images` 因为用户通用参考图直传参数未确认而保持 `null`（ID-LoRA / 多参考图工作流可通过导入你自己的模板并映射 `LoadImage` 字段使用）。
