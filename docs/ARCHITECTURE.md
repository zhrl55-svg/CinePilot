# AI Director Studio 系统架构设计

- 版本：v0.1
- 原则：本地单用户优先、模块化单体、统一领域模型、适配器隔离、数据可追溯；不建设 CinePilot 托管云服务。

## 1. 技术选型（建议）
- Web：React + TypeScript；样式可用 Tailwind CSS。
- API：Python + FastAPI + Pydantic。
- 存储：SQLite 本地持久化；商业交付保持本机数据边界，不引入多租户服务端数据库。
- ORM/迁移：SQLAlchemy + Alembic。
- 测试：pytest、前端 Vitest、端到端 Playwright。
- AI：可替换的 LLM Provider 接口；默认离线/本地执行，第三方 LLM 仅使用用户自有凭据并在发送前清楚说明。
- 部署：开发用 Docker Compose 或本机运行；商业方向为 Windows 本地服务，不拆微服务、不提供云端托管。发布构建把 `frontend/dist` 作为静态资源由 FastAPI 同源提供；开发时继续使用 Vite。

## 2. 逻辑模块
1. `project`：项目与源文本管理。
2. `director`：故事/场景/镜头的分层规划，输出结构化草稿。
3. `storyboard`：镜头编辑、排序、时间线、版本。
4. `bible`：角色、场景及锁定属性。
5. `model_registry`：模型版本能力、限制、证据与验证状态。
6. `prompt_compiler`：统一分镜转模型专用提示词与素材要求。
7. `compatibility`：参数约束、能力缺失、未知能力检查。
8. `export`：JSON、CSV、Markdown 制作包。
9. `local_engine_gateway`：连接本机 ComfyUI/tela；只管理本地任务与素材，不承载 CinePilot 云端推理。第三方计费节点必须预检并提示确认。

依赖方向：UI → API → 应用服务 → 领域对象/存储接口；模型适配器只接收规范化镜头与模型能力，不直接修改数据库。

## 3. 关键数据流
`输入剧本 → 规划任务 → LLM JSON → Schema 校验 → 分镜草稿 → 人工编辑 → 兼容性检查 → 模型适配编译 → 导出`。

LLM 生成与编辑分离：失败时保留原始输入、已有分镜和错误记录；每次编译生成不可变快照，便于追溯。

## 4. 核心接口（初版建议）
| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/projects` | 创建项目 |
| GET | `/api/projects/{id}` | 获取项目 |
| PATCH | `/api/projects/{id}` | 修改项目 |
| POST | `/api/projects/{id}/storyboard/generate` | 生成分镜草稿 |
| GET | `/api/projects/{id}/shots` | 列出镜头 |
| PATCH | `/api/shots/{id}` | 修改镜头 |
| POST | `/api/shots/reorder` | 批量调整顺序 |
| GET | `/api/model-versions` | 查询模型版本与能力 |
| POST | `/api/prompts/compile` | 按目标模型编译 |
| POST | `/api/compatibility/check` | 校验镜头与模型 |
| GET | `/api/projects/{id}/export?format=json` | 导出项目 |

写入 API 使用 Pydantic 校验，统一错误结构 `{code,message,details,request_id}`；本机服务仅绑定回环地址。若用户主动开放局域网访问，必须开启鉴权、限流、请求大小限制与来源白名单，并明确这不是受支持的多租户托管形态。

## 5. 领域契约
`Shot` 的标准字段：`id, project_id, scene_id, order_index, start_ms, duration_ms, character_ids, shot_size, camera_angle, camera_motion, action, narrative_purpose, director_notes`。

`CompiledPrompt`：`shot_id, model_version_id, template_version, positive_prompt, negative_prompt(optional), required_assets, suggested_parameters, warnings, created_at`。

`CompatibilityIssue`：`severity (error|warning|info), code, field, expected, actual, explanation, proposed_action`。

所有模型参数必须从已验证注册表读取；未知参数标记 `unknown`，不能假定支持。

## 6. 适配器契约
```python
from typing import Protocol

class ModelAdapter(Protocol):
    def compile(self, shot: dict, capabilities: dict) -> dict: ...
    def validate(self, shot: dict, capabilities: dict) -> list[dict]: ...
```

每个适配器应带：`provider/model/version`、模板版本、输入需求、单元测试样例、能力来源与最近验证日期。不得仅根据产品名称推断版本能力。

## 7. 任务与异常处理
AI 生成属于长操作：MVP 可使用应用内异步任务并持久化状态 `queued/running/succeeded/failed`；生产部署前评估独立任务队列。接口需支持幂等请求标识、防重复提交、超时与取消。日志记录 request_id、耗时和错误码，不记录密钥与完整私密脚本。

## 8. 安全与部署
- 通过环境变量或密钥管理系统注入凭据，提供 `.env.example` 而非真实 `.env`。
- 用户上传文件做格式、大小与路径校验；避免路径穿越。
- 本地 API 限流、CORS 白名单、依赖安全扫描；生产交付默认只监听 `127.0.0.1`，不得以鉴权关闭的配置暴露公网。
- 数据库定期备份；恢复流程需实测。
- 第三方模型 API 只在获得用户授权且条款允许时调用。
- 项目、剧本、参考素材、输出视频、数据库和日志默认只留在本机；诊断导出需由用户主动触发并可检查内容。
- 安装器与升级包应进行发行签名和校验；许可证验证不得阻塞用户读取、导出或备份自己的项目数据。

## 9. 仓库结构
```text
ai-director-studio/
  frontend/src/{pages,components,services,types}/
  backend/app/{api,domain,services,adapters,db,schemas}/
  backend/tests/
  docs/
  migrations/
  docker-compose.yml
  .env.example
  README.md
```

## 10. 架构决策记录（ADR）
- ADR-001：先用模块化单体，减少部署复杂度。
- ADR-002：统一镜头数据为唯一事实来源，编译产物单独保存。
- ADR-003：模型能力版本化，未验证能力禁止自动断言。
- ADR-004：首发只导出提示词，不承诺自动调用所有平台。
- ADR-005：商业方向为本地专业版，不提供 CinePilot 云端项目、云 GPU、托管密钥、代付或多租户 SaaS。
- ADR-006：第三方在线 LLM 若保留，仅作为用户自带密钥的可选外部服务；界面需在请求前说明数据发送对象和费用归属。
