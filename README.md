# CinePilot 全栈工程 v0.3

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
pytest -q
```
前端测试、类型检查与构建：
```bash
cd cinepilot/frontend
npm ci
npm test          # Vitest 组件/单元测试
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

## LLM 配置与费用边界
- **默认 `LLM_PROVIDER=mock`**：纯本地确定性分词与场景分桶模拟，不发起任何网络请求、不产生费用。
- 启用真实 LLM 需显式在环境变量或 `.env` 配置 `LLM_PROVIDER=openai_compatible` 及 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`，系统才会向该端点发送请求（可能产生第三方 API 费用，请自行确认额度）。日志与错误信息会对 API Key 做 `***REDACTED***` 脱敏。
- 分镜生成先校验 JSON Schema 再落库：畸形 JSON / 超时会按 `LLM_MAX_RETRIES` 自动重试，最终失败仅把任务标记为 `failed` 并返回结构化错误，**绝不覆盖项目原有分镜**。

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
- **已停服模型记录**：`veo-3.1-generate-preview` 按官方视频页公告（Preview 已于 2026-10-22 停服）标记为 `deprecated`，能力一律 `null` 并附官方停服证据，编译回退通用草稿并警告，不误导使用旧接口。
- **未核实平台保持未接入**：Sora（platform.openai.com 本机访问超时）、Runway（docs.runwayml.com 返回 403）、可灵 Kling（文档站为客户端渲染 SPA 未取到接口参数正文）。遵循「未核实不猜测」原则，**没有**为它们编造模型版本或能力参数。
- MVP 只承诺提示词导出与参数建议（`prompt_export`），不会自动调用上述平台的视频生成计费接口。
- 一致性检查为字段规则型检查，不承诺图像级一致性。
- 初始迁移 `0001` 使用 `Base.metadata.create_all` 骨架；`0002`、`0003` 使用显式 `op.create_table` / `batch_alter_table` 且幂等检查表/列。
- Vite API 代理目标由 `vite.config.ts` 默认指向 `http://127.0.0.1:8000`。
