<div align="center">

# 🎬 CinePilot · AI Director Studio

**从一段剧本、一句歌词意境，到分镜、参考图与成片——一站式 AI 导演工作台**

[![CI](https://github.com/zhrl55-svg/CinePilot/actions/workflows/ci.yml/badge.svg)](https://github.com/zhrl55-svg/CinePilot/actions)
[![License: MIT](https://img.shields.io/badge/License-MIT-purple.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React 18](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.x-3178C6?logo=typescript&logoColor=white)](https://www.typescriptlang.org/)

**简体中文** · [English](README.en.md)

</div>

---

## ✨ 项目亮点

CinePilot 是一个**本地优先（Local-first）**的 AI 影视创作工作台。它把「剧本理解 → 分层分镜 → 角色/场景一致性 → 多模型提示词编译 → 本地视频生成 → 成片合成」串成一条可追踪、可回滚、安全可控的工作流。

**产品方向：本地专业工具。** CinePilot 不提供云端账号、项目托管、云 GPU、代充或代付。项目数据与本地生成素材保存在你的电脑上；如选择在线 LLM，使用你自己的 API Key，提交前由你控制数据发送和费用。ComfyUI 工作流若包含第三方计费节点，CinePilot 会单独提示并要求确认。

- 🪄 **AI 编剧 / 作词工作台**：说出想法或构思，让大模型一键生成故事剧本或歌词，也可按指令润色现有文本；支持一键直达生成分镜草稿（优先调用你配置的 LLM，未配置时提供明确标注的离线基础骨架）。
- 🧠 **聪明的剧本分镜**：支持调用你自接的大模型（OpenAI 兼容接口 / Ollama / LM Studio / DeepSeek / 豆包），内置电影语法导演提示词（动作三拍拆解、正反打 Shot / Reverse-Shot、180° 轴线、景别节奏）；即使不配任何 Key，本地离线引擎也能识别场次、角色台词与动作，自动生成定场全景 + 正反打。
- 🎭 **自动建角色与场景卡**：分镜草稿自动抽取角色外貌/服装与场景环境/光线，同名卡自动复用、不重复建，并自动绑定到对应镜头。支持锁定关键属性做一致性检查。
- 🖼️ **角色/场景视觉资产**：角色库与场景库可用本地 ComfyUI + Z-Image-Turbo INT8 生图，也可复制提示词并导入外部图片；确认后自动注入所有匹配分镜的参考图，并保留在资产库中。
- 🔧 **本地引擎管理**：设置中选择 ComfyUI/tela 安装目录并扫描工作流、模型；角色/场景生图可用内置 Z-Image-Turbo 或选定的本地 ComfyUI API 工作流。tela 面板会检查官方新版本，用户确认后在后台下载、校验并更新程序，保留模型目录。
- 🖼️ **镜头级参考图**：在分镜编辑器里直接给每个镜头挂一张或多张参考图，标记「首帧 / 尾帧 / 参考图」角色、拖拽排序。首帧和尾帧会被严格用于首尾帧锁定生成。
- 🌐 **聚焦常用视频模型**：模型列表保留本地 Wan 2.2、LTX-2.3/2.5、MiniMax H3，以及在线 Gemini Omni、Kling 的提示词适配。模型卡片标明本地生成、本地工作流或在线提示词适配，避免混淆运行方式。
- 🎞️ **本地双引擎真实出片**：
  - **tela · MiniMax H3**（F013）：后台无窗口拉起、懒加载权重、闲置自动释放显存；自动匹配文生（T2VA）、首尾帧锁定（FL2VA，原生 `first_frame`/`last_frame`）与参考图（Ref2VA）。
  - **ComfyUI · LTX-2.5**：支持 Headless 后台启动/停止（**只停自己拉起的进程，绝不动你自己开的进程**），一键预检与云端计费节点拦截。
- 🎬 **本地成片合成**：自动汇总镜头已生成的视频，ffmpeg 合成统一分辨率与时长、交叉叠化转场、中文 SRT 字幕与五声音阶氛围配乐，直接输出可播放的 MP4 MV。
- 🛡️ **安全与数据可控**：草稿生成默认保留现有分镜，确认后才导入，失败不覆盖；API Key 本地保存且只掩码回显；云端计费节点每次都需显式确认；支持 SQLite 在线备份恢复。

---

## 📸 界面预览

| 分镜编辑器（镜头列表 / 预览 / 中英文提示词 / 参考图） | AI 导演与本地/云端 LLM 配置 |
| :---: | :---: |
| ![分镜编辑器](docs/assets/screenshots/storyboard-editor.png) | ![AI 导演与 LLM 配置](docs/assets/screenshots/ai-director-llm.png) |

支持 **明 / 暗双主题** 与 **85%～130% 字号调节**，自动记忆偏好，并适配窄窗口响应式布局。

---

## 🎛️ 显存协调与素材版本管理（新增）

- **GPU 显存协调器**：在「本地 tela H3」或「本地 ComfyUI」页顶部可实时查看两个引擎的显存占用状态（离线 / 在线空闲 / 驻留显存 / 生成中）。提交生成任务前，系统会**自动让另一引擎通过自身 `/free` 接口卸载空闲模型**（绝不杀进程、绝不中断正在执行的任务）；若对方正在渲染，则返回 409 提示你先等待或取消，杜绝双引擎抢显存卡死。
- **镜头预览直接播成片**：在「分镜编辑器」中，如果当前镜头已有本地生成好的视频，预览框会直接播放该视频（默认展示最新一条），左上角可随时切换「▶ 成片 / 参考图」。
- **素材过期提醒**：每次提交生成会记录当时的镜头提示词、景别/时长与参考图指纹（`shot_fingerprint`）。之后如果你改了镜头的中/英文提示词、运镜时长或参考图，之前的视频会被自动标记为「⚠ 提示词已修改，此视频为旧版素材」，MV 合成面板也会标出旧版素材，避免把旧片拼进新分镜。历史已生成任务因无指纹记录不会误报过期。

## 🏗️ 系统架构

```mermaid
flowchart LR
    subgraph FE["前端 · React 18 + TypeScript + Vite"]
        A1["项目与剧本输入<br/>LLM 配置面板"]
        A2["分镜编辑器<br/>参考图 · 中英提示词"]
        A3["角色与场景库<br/>模型适配编译"]
        A4["本地生成面板<br/>tela H3 / ComfyUI"]
        A5["导出与 MV 合成"]
    end

    subgraph BE["后端 · FastAPI + SQLAlchemy + SQLite"]
        B1["分镜规划器 planner<br/>Schema 校验 / 重试 / 幂等任务"]
        B2["离线分镜引擎<br/>对话正反打 · MV 意境"]
        B3["自动建卡 draft_assets<br/>角色 / 场景复用与绑定"]
        B4["模型注册表与适配器<br/>英文提示词编译"]
        B5["本地引擎适配层<br/>tela.py / comfyui.py"]
        B6["ffmpeg MV 合成器<br/>mv_render.py"]
    end

    LLM["OpenAI 兼容 LLM<br/>Ollama / LM Studio / 云端 API"]
    TELA["本地 tela serve :8765<br/>MiniMax H3 INT4"]
    COMFY["本地 ComfyUI :8188<br/>LTX-2.5 原生工作流"]
    DB[("SQLite · cinepilot.db<br/>Alembic 0008")]

    FE --> BE
    B1 --> LLM
    B1 --> B2
    B1 --> B3 --> DB
    B4 --> DB
    B5 --> TELA
    B5 --> COMFY
    B5 --> B6
```

---

## 🚀 快速开始

### 环境要求
- **Python 3.12+**
- **Node.js 20+**（仅首次安装/构建界面时需要；构建后运行不需要 Node 常驻）
- **FFmpeg**（仅 MV 合成与视频抽帧需要，需加入 PATH）
- 可选：**ComfyUI**（用于本地 LTX-2.5 出片）或 **tela**（用于本地 MiniMax H3 出片）

### 方式一：Windows 一键启动（推荐）

首次安装先运行安装准备脚本。它会创建后端虚拟环境、安装 Python/前端依赖、构建静态界面并迁移数据库；不会下载模型权重或自动安装第三方生成引擎：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install_cinepilot.ps1
```

也可以双击 [`scripts/install_cinepilot.bat`](scripts/install_cinepilot.bat) 执行相同准备流程。

脚本会检查 Python 3.12+ 与 Node.js 20+。FFmpeg 缺失时会警告，分镜可继续使用，但 MV 合成与视频抽帧不可用。之后双击运行 [`scripts/start_cinepilot.bat`](scripts/start_cinepilot.bat)：
- 检测到构建好的界面时，以单个本机服务启动，浏览器打开 `http://127.0.0.1:8000`；此运行模式不需要 Node.js 常驻。
- 尚未构建界面时回退到开发模式，分别启动后端与 Vite。
- 每次启动前执行数据库迁移，原有数据库不会被安装准备脚本删除。

### 正常退出本地后端

点击工作台右上角「退出后端」，或双击 [`scripts/stop_cinepilot.bat`](scripts/stop_cinepilot.bat)。退出前会检查生成和更新任务，存在运行中任务时会提示等待。正常退出会停止本后端托管的引擎，外部启动的引擎不受影响。

使用旧版 `uvicorn` 命令启动的实例需要先在原控制台按 `Ctrl+C`，之后通过启动脚本启动即可使用退出功能。开发模式下的 Vite 前端可单独关闭。

只想检查环境、不安装依赖时，可运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\check_local_prerequisites.ps1
```

### 方式二：手动启动（Windows / macOS / Linux）

开发者可按以下方式启动开发服务器：

**后端（终端 1）**
```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows PowerShell 使用: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
alembic upgrade head
python -m app.serve --host 127.0.0.1 --port 8000
```

**前端（终端 2）**
```bash
cd frontend
npm install
npm run dev
```

访问：
- 工作台界面：`http://localhost:5173`
- 交互式 API 文档（Swagger）：`http://localhost:8000/docs`

### 方式三：Docker Compose
```bash
docker compose up --build
```
访问 `http://localhost:5173`（SQLite 数据保存在独立 Docker 数据卷中；端口只绑定本机回环地址，Compose 内的 Vite 通过容器网络连接 API）。

---

## 🧠 接入你的大语言模型（LLM）

打开「**AI 导演 / 剧本**」页，点击顶部的「🧠 分镜大模型（LLM）引擎 → 配置本地 / 云端 API」：

| 预设 | Base URL | 模型示例 | 说明 |
|---|---|---|---|
| **本地免费离线分镜** | — | `mock` | 无需 Key、不联网、零费用；内置对话正反打与 MV 意境分镜器 |
| **本地 Ollama（免费）** | `http://127.0.0.1:11434/v1` | `qwen2.5:7b-instruct` | 先运行 `ollama run qwen2.5:7b-instruct`，API Key 可留空 |
| **本地 LM Studio（免费）** | `http://127.0.0.1:1234/v1` | 已加载的模型名 | 在 LM Studio 中开启 Local Server 后填入模型名 |
| **DeepSeek（云端）** | `https://api.deepseek.com/v1` | `deepseek-chat` | 复杂多角色剧本理解效果好，需填你自己的 API Key（按厂商计费） |
| **火山方舟豆包（云端）** | `https://ark.cn-beijing.volces.com/api/v3` | 接入点 ID（`ep-...`） | 填你自己的 API Key（按厂商计费） |
| **自定义 OpenAI 兼容接口** | 任意 `/v1` 兼容地址 | 任意模型 | 支持 vLLM、LiteLLM、各类中转网关等 |

**安全与费用说明**：
- 配置保存在本机 `backend/data/llm_config.json`（已被 `.gitignore` 忽略），接口与界面只回显掩码（`前3位…后4位`）。
- 保存配置本身不联网；「测试连接」只在你主动点击时发送一条极简测试请求。
- 未配置外部模型时默认使用本地离线引擎，绝不会意外扣费。

---

## 🎞️ 本地视频生成路线对比

| 路线 | 模型与底模 | 参考图支持 | 默认提示词 | 安全边界 |
|---|---|---|---|---|
| **tela serve**（`127.0.0.1:8765`） | MiniMax H3 INT4（`fl2va` / `ref2va`）+ AnyFlow2 4 步 LoRA | 有首帧/尾帧 → 自动 **FL2VA** 严格锁定首尾帧（传原生 `first_frame`/`last_frame` 字段）；只有普通参考图 → 自动 **Ref2VA**（前 3 张） | 镜头英文视觉提示 + 角色/场景卡英文设定编译的 H3 六段式 | 支持无窗口后台拉起与懒加载；仅停止 CinePilot 自己托管的进程 |
| **ComfyUI**（`127.0.0.1:8188`） | LTX-2.5 原生权重（`ltx-2.5` 预设，8n+1 帧网格 @ 24fps） | 模板含 `input_image` 槽位时自动上传镜头的首帧（或第一张普通参考图） | 英文视觉提示 + 角色/场景英文设定 | Headless 后台启停；提交必须确认本地 GPU；含云端计费节点强制二次确认且不可跳过 |

> **显卡调度提示**：12GB 显存单卡环境下，请避免让 tela 权重驻留和 ComfyUI 大模型同时跑——切换引擎前可在对应页面点停止服务（或调用 ComfyUI `/free`），让 GPU 干净切换。

---

## 🎬 用一段歌词意境制作 MV（实测案例：《呼伦贝尔大草原》）

1. 在「AI 导演 / 剧本」输入歌词或意境文案，点击「生成 AI 分镜草稿」。本地的意境分镜器（`mv_storyboard.py`）会自动滤掉大纲标题和抽象说明，优先提取具象电影画面句，生成清晨金光、草海起伏、银色河流、山坡骏马、孤独旅人、夕阳染红天际等意象镜头。
2. 去「本地 tela H3」或「本地 ComfyUI」页为镜头生成视频（支持按尺寸档位快速试跑）。
3. 到「导出中心」顶部的 MV 合成面板，勾选字幕与配乐，一键用本地 ffmpeg 合成完整 MP4 并在页面直接播放。

---

## 🗂️ 项目结构

```text
CinePilot/
├── backend/
│   ├── app/
│   │   ├── api/              # REST 路由（项目、镜头、分镜任务、LLM 设置、参考图、tela、ComfyUI、MV 合成）
│   │   ├── adapters/         # LLM 客户端（Mock / OpenAI 兼容 + 降级重试）与视频模型提示词适配器
│   │   ├── db/               # SQLAlchemy 模型与数据库会话
│   │   ├── services/         # 分镜规划、离线分镜器、自动建卡、英文翻译、MV 合成、引擎进程管理
│   │   └── schemas/          # Pydantic 请求/响应模型
│   ├── alembic/versions/     # 数据库迁移脚本（当前 head: 0007）
│   └── tests/                # pytest 测试套件
├── frontend/
│   └── src/                  # React 组件、主题样式、Vitest 测试
├── docs/                     # PRD、API 规格、架构、数据库、Schema 等详细文档
├── scripts/                  # Windows 一键启动脚本
└── docker-compose.yml
```

---

## ✅ 测试与质量门禁

```bash
# 后端（在 backend/ 下）
ruff check app tests
pytest -q
pip-audit -r requirements.txt   # 可选：依赖安全扫描

# 前端（在 frontend/ 下）
npm ci
npm test
npm run build
npm audit --audit-level=high
```

当前基线：后端 **69 个 pytest 全部通过**、前端 **19 个 Vitest 用例全部通过**，GitHub Actions CI 自动执行测试、构建与 `npm audit`。

---

## 🔐 安全设计与边界

- **本地优先**：默认无鉴权面向本机单用户（`AUTH_ENABLED=false`）；如需局域网/对外暴露，请开启 `AUTH_ENABLED=true` 并设置高强度 `API_AUTH_TOKEN`。
- **默认不写坏原稿**：分镜任务支持 `Idempotency-Key` 幂等键；默认生成草稿，用户显式确认后才 `apply` 到项目，失败绝不覆盖原分镜；替换分镜或删除镜头前会明确提示参考图等关联资源的变化。
- **密钥零外泄**：API Key 只存在本机配置文件，日志与错误返回统一做脱敏处理。
- **付费红线**：系统不会静默提交云端计费节点；含云端节点的 ComfyUI 工作流**不提供「不再提醒」**，每次提交都必须确认扣费风险。

## 🗃️ 数据备份与恢复

双击 [`scripts/backup_cinepilot.bat`](scripts/backup_cinepilot.bat) 可创建本地快照，包含经完整性校验的 SQLite 备份和 `backend/data` 副本。快照**未加密**，可能包含 LLM API Key、tela 凭据、参考图和生成视频，请只保存在受控磁盘，不要上传或分享。脚本不会自动删除旧快照。

```bash
cd backend
# 在线一致性备份到 backups/（可执行 verify 校验备份文件完整性）
.venv/Scripts/python.exe scripts/db_backup.py backup --db cinepilot.db --dir backups
.venv/Scripts/python.exe scripts/db_backup.py verify --file backups/<备份文件>.db

# 恢复到独立文件（绝不默认覆盖现有非空数据库；覆盖需显式加 --overwrite，覆盖前会自动做安全备份）
.venv/Scripts/python.exe scripts/db_backup.py restore --file backups/<备份文件>.db --target restore_check.db
```

恢复默认写入新目标文件。确认内容后，关闭 CinePilot，再按需使用 `--overwrite` 恢复到正式数据库；覆盖前会先创建安全备份。`backend/data` 中的本地文件需从同一快照手动恢复。

## 📚 详细文档

- [产品需求文档（PRD）](docs/PRD.md)
- [API 接口规范](docs/API_SPEC.md)
- [系统架构说明](docs/ARCHITECTURE.md)
- [数据库设计](docs/DATABASE.md)
- [JSON Schema 说明](docs/SCHEMA.md)
- [开发计划](docs/DEVELOPMENT_PLAN.md)
- [支持与服务](docs/SUPPORT_SERVICES.md)

## 🚧 路线图与已知边界

- 在线模型（Gemini Omni / Kling）目前提供版本化提示词编译与离线预览；CinePilot 不会托管这些模型的生成、密钥或费用。本地可部署目标包括 Wan 2.2、LTX 与 MiniMax H3，其中 Wan 2.2 使用用户导入的 ComfyUI 工作流。用户自有 API/ComfyUI 计费节点属于可选的第三方服务，费用由用户与服务商结算。
- 本地多引擎的全局显存串行调度器仍在完善中，跨引擎切换前建议手动释放前一个引擎的显存。
- 后续商业化工作聚焦 Windows 安装包、首次运行诊断、升级回滚、本地数据备份恢复、商用许可清单和付费试点；不规划 CinePilot 云端版或多租户 SaaS。详见 [本地商业交付开发计划](docs/DEVELOPMENT_PLAN.md)。

## 📄 开源许可证

本项目采用 [MIT License](LICENSE) 开源。第三方模型权重（如 LTX-2.5、MiniMax H3、Gemma 等）受其各自许可证约束，商用前请查阅对应模型官方许可条款。
