<div align="center">

# 🎬 CinePilot · AI Director Studio

**From a screenplay or a song's mood to storyboards, reference images, and a finished film — all in one AI director's workbench.**

[![CI](https://github.com/zhrl55-svg/CinePilot/actions/workflows/ci.yml/badge.svg)](https://github.com/zhrl55-svg/CinePilot/actions)
[![License: MIT](https://img.shields.io/badge/License-MIT-purple.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React 18](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.x-3178C6?logo=typescript&logoColor=white)](https://www.typescriptlang.org/)

[简体中文](README.md) · **English**

</div>

---

## ✨ Highlights

CinePilot is a **local-first** AI filmmaking workbench that connects **script understanding → hierarchical storyboarding → character/scene consistency → model-specific prompt compilation → local video generation → final film assembly** into a traceable, reversible, and safe workflow.

**Product direction: a local professional tool.** CinePilot does not provide hosted accounts, cloud project storage, cloud GPUs, or managed model billing. Projects and locally generated media stay on your computer. If you configure an online LLM, you use your own API key and control what is sent and billed. Third-party billing nodes in ComfyUI workflows require a separate warning and confirmation.

- 🪄 **AI Writer & Lyricist**: Describe an idea to generate a full story script or lyrics via your LLM, or refine existing text with custom instructions. One-click handoff to storyboard generation (offline scaffold fallback with clear labeling when no LLM is set).
- 🧠 **Smarter storyboarding**: Plug in any OpenAI-compatible LLM (Ollama, LM Studio, DeepSeek, Doubao, or your own gateway) powered by a director-grade system prompt (action beat breakdown, shot/reverse-shot, 180° rule, shot pacing). Even **without any API key**, the built-in offline planner recognizes scenes, character dialogue, and actions to produce establishing shots and shot/reverse-shot sequences.
- 🎭 **Automatic character & scene cards**: Storyboard drafts automatically extract character looks/wardrobe and scene environment/lighting, reusing existing cards by name (never duplicating) and binding them to shots. Supports locked attributes and consistency checks.
- 🖼️ **Per-shot reference images**: Attach one or many reference images to each shot right inside the storyboard editor. Tag them as **Reference / First Frame / Last Frame** and reorder. First and last frames are strictly honored during generation.
- 🌐 **Model-specific English prompts**: Dedicated compilers for Gemini Omni, Seedance 2.0, Runway Gen-4.5, Kling 3.0, and local LTX-2.3/2.5 and MiniMax H3. Automatically injects English character/scene traits and keeps Chinese dialogue out of video prompts. Edit the Chinese prompt and auto-generate a polished English prompt via your LLM (with an offline glossary fallback).
- 🎞️ **Real local generation (dual engines)**:
  - **tela · MiniMax H3** (F013): Headless background launch, lazy weight loading, automatic idle VRAM release. Automatically chooses **T2VA** (text-to-video), **FL2VA** (first/last-frame locking via native `first_frame`/`last_frame`), or **Ref2VA** (reference-to-video).
  - **ComfyUI · LTX-2.5**: Headless start/stop (**only stops processes CinePilot itself spawned — never yours**), preflight checks, and cloud-billing node blocking.
- 🎬 **Local MV assembly**: Collects generated shot videos and uses ffmpeg to normalize resolution/duration, apply crossfade transitions, burn Chinese SRT subtitles, and add synthesized pentatonic ambient music — exporting a ready-to-play MP4.
- 🛡️ **Safety & data control**: Drafts never overwrite existing shots until explicitly applied; failed runs leave your storyboard untouched; API keys are stored locally and shown only masked; cloud-billing nodes always require explicit confirmation; online SQLite backup/restore included.

---

## 📸 Screenshots

| Storyboard Editor (shots, preview, CN/EN prompts, reference images) | AI Director & LLM Settings (local & cloud) |
| :---: | :---: |
| ![Storyboard Editor](docs/assets/screenshots/storyboard-editor.png) | ![AI Director LLM Settings](docs/assets/screenshots/ai-director-llm.png) |

Includes **Dark / Light themes**, **85%–130% font scaling** (persisted locally), and a responsive layout for narrower windows.

---

## 🎛️ VRAM Coordination & Stale Asset Tracking (New)

- **GPU VRAM coordinator**: A status bar at the top of the tela / ComfyUI pages shows live VRAM residency. Before submitting a generation job, CinePilot **automatically asks the other engine to release idle model memory via its own `/free` API** (never killing processes, never interrupting running jobs). If the other engine is busy, submission is refused with HTTP 409 instead of colliding on GPU memory.
- **Play generated videos right in the Storyboard Editor**: When a shot already has generated video, the preview box plays it immediately, with a one-click toggle between **▶ Video / Reference Image**.
- **Stale asset tracking**: Each job records a fingerprint of the shot's prompt, framing/duration, and reference images. If you later edit the prompt or refs, the previous video is flagged **"Prompt changed — outdated asset"** in the preview and MV panel (legacy jobs without fingerprints are never false-flagged).

## 🏗️ Architecture

```mermaid
flowchart LR
    subgraph FE["Frontend · React 18 + TypeScript + Vite"]
        A1["Projects & Script Input<br/>LLM Settings Panel"]
        A2["Storyboard Editor<br/>Reference Images · CN/EN Prompts"]
        A3["Bible & Model Registry<br/>Prompt Compilation"]
        A4["Local Generation Panels<br/>tela H3 / ComfyUI"]
        A5["Export & MV Composer"]
    end

    subgraph BE["Backend · FastAPI + SQLAlchemy + SQLite"]
        B1["Storyboard Planner<br/>JSON Schema validation / retry / idempotent jobs"]
        B2["Offline Planners<br/>Dialogue shot/reverse-shot · MV mood"]
        B3["Asset Auto-Builder<br/>Character / Scene reuse & binding"]
        B4["Model Adapters<br/>English prompt compilation"]
        B5["Engine Integrations<br/>tela.py / comfyui.py"]
        B6["ffmpeg MV Composer<br/>mv_render.py"]
    end

    LLM["OpenAI-compatible LLM<br/>Ollama / LM Studio / Cloud APIs"]
    TELA["Local tela serve :8765<br/>MiniMax H3 INT4"]
    COMFY["Local ComfyUI :8188<br/>LTX-2.5 native workflow"]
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

## 🚀 Quick Start

### Requirements
- **Python 3.12+**
- **Node.js 20+** (needed for initial setup/UI builds; Node does not need to stay running afterward)
- **FFmpeg** (only for MV assembly and frame extraction; add it to `PATH`)
- Optional: **ComfyUI** (for local LTX-2.5 generation) or **tela** (for local MiniMax H3 generation)

### Option 1: One-click Windows launcher (Recommended)

For the first setup, run the bootstrap script. It creates the backend virtual environment, installs Python and frontend dependencies, builds the static UI, and migrates the database. It does not download model weights or install third-party generation engines:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install_cinepilot.ps1
```

You can also double-click [`scripts/install_cinepilot.bat`](scripts/install_cinepilot.bat) to run the same setup.

The script checks for Python 3.12+ and Node.js 20+. If FFmpeg is missing, it warns and continues; storyboard work remains available, while MV assembly and frame extraction do not. Then double-click [`scripts/start_cinepilot.bat`](scripts/start_cinepilot.bat):
- With a built UI, it starts one local service at `http://127.0.0.1:8000`; Node.js does not need to stay running.
- Without a built UI, it falls back to the development setup with separate backend and Vite servers.
- The launcher applies database migrations; the setup script does not delete an existing database.

To check the environment without installing dependencies:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\check_local_prerequisites.ps1
```

For development, you can still run the backend and Vite server separately:
- Idempotent: re-running reuses already running instances

### Graceful local shutdown

Use the **退出后端** button in the studio or run `scripts/stop_cinepilot.bat` on Windows. The backend checks for active jobs and stops only engines it started. External engines remain running. Instances started with the old Uvicorn command must first be stopped with Ctrl+C in their original console.

### Option 2: Manual start (Windows / macOS / Linux)

**Backend (Terminal 1)**
```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
alembic upgrade head
python -m app.serve --host 127.0.0.1 --port 8000
```

**Frontend (Terminal 2)**
```bash
cd frontend
npm install
npm run dev
```

Open:
- Studio UI: `http://localhost:5173`
- Interactive API docs (Swagger): `http://localhost:8000/docs`

### Option 3: Docker Compose
```bash
docker compose up --build
```
Visit `http://localhost:5173` (SQLite data persists in a dedicated Docker volume; host ports bind to loopback, and Vite reaches the API over the Compose network).

---

## 🧠 Connecting Your LLM

Go to **AI Director / Script**, and click **🧠 Storyboard LLM Engine → Configure Local / Cloud API**:

| Preset | Base URL | Model example | Notes |
|---|---|---|---|
| **Built-in offline (mock)** | — | `mock` | Free, offline, no key needed; handles dialogue shot/reverse-shot and MV mood scripts |
| **Local Ollama (free)** | `http://127.0.0.1:11434/v1` | `qwen2.5:7b-instruct` | Run `ollama run qwen2.5:7b-instruct` first; API key can be left blank |
| **Local LM Studio (free)** | `http://127.0.0.1:1234/v1` | Loaded model name | Enable Local Server in LM Studio first |
| **DeepSeek (cloud)** | `https://api.deepseek.com/v1` | `deepseek-chat` | Great for complex multi-character scripts; requires your API key (billed by provider) |
| **Volcengine Doubao (cloud)** | `https://ark.cn-beijing.volces.com/api/v3` | Endpoint ID (`ep-...`) | Requires your API key (billed by provider) |
| **Custom OpenAI-compatible** | Any `/v1` compatible URL | Any model | Works with vLLM, LiteLLM, and gateways |

**Privacy & billing**: Saved to `backend/data/llm_config.json` on your machine (git-ignored). Saving never sends a network request; **Test Connection** sends a tiny ping only when clicked.

---

## 🎞️ Local Video Generation Engines

| Engine | Model & weights | Reference image handling | Default prompt | Safety guardrails |
|---|---|---|---|---|
| **tela serve** (`127.0.0.1:8765`) | MiniMax H3 INT4 (`fl2va` / `ref2va`) + AnyFlow2 4-step LoRA | First/last frame tagged → **FL2VA** locks first/last frames via native `first_frame` / `last_frame`; ordinary refs → **Ref2VA** (up to 3) | 6-section H3 prompt compiled from English visual prompt + character/scene English traits | Headless launch & lazy load; stops only CinePilot-managed processes |
| **ComfyUI** (`127.0.0.1:8188`) | LTX-2.5 native weights (`ltx25_t2v` preset, 8n+1 frames @ 24fps) | Auto-uploads the shot's first frame (or first reference image) into `input_image` | English visual prompt + English character/scene traits | Headless start/stop; local GPU confirmation required; cloud-billing nodes always require explicit confirmation |

> **GPU tip**: On a single 12GB GPU, avoid running resident tela weights and a ComfyUI model at the same time. Stop or free VRAM from one engine before switching to the other.

---

## 🎬 Making an MV from Lyrics / Mood (Verified Example: *Hulunbuir Grassland*)

1. Paste lyrics or a mood description into **AI Director / Script** and click **Generate AI Storyboard Draft**. The offline mood planner extracts concrete visual imagery (dawn light, rippling grass sea, winding river, horses on a ridge, a solitary figure, sunset) rather than outline headers.
2. Generate shot videos on **Local tela H3** or **Local ComfyUI** (pick the 640×352 quick-test size tier for fast previews).
3. Open **Export Center** → MV panel, enable subtitles/music, and click render to produce a full MP4 locally with ffmpeg.

---

## 🗂️ Repository Structure

```text
CinePilot/
├── backend/
│   ├── app/
│   │   ├── api/              # REST routes (projects, shots, storyboard jobs, LLM settings, refs, tela, ComfyUI, MV)
│   │   ├── adapters/         # LLM clients (Mock / OpenAI-compatible with fallback) & video prompt adapters
│   │   ├── db/               # SQLAlchemy models & session management
│   │   ├── services/         # Planner, offline storyboard engines, asset auto-creation, translation, MV render, process managers
│   │   └── schemas/          # Pydantic request/response schemas
│   ├── alembic/versions/     # Database migrations (current head: 0007)
│   └── tests/                # pytest suite
├── frontend/
│   └── src/                  # React components, theme styles, Vitest tests
├── docs/                     # PRD, API spec, architecture, database, schema docs
├── scripts/                  # Windows one-click launcher
└── docker-compose.yml
```

---

## ✅ Tests & Quality Gates

```bash
# Backend (in backend/)
ruff check app tests
pytest -q
pip-audit -r requirements.txt   # optional dependency audit

# Frontend (in frontend/)
npm ci
npm test
npm run build
npm audit --audit-level=high
```

Baseline: **69 backend pytest tests** and **19 frontend Vitest tests** all pass. GitHub Actions CI runs tests, production builds, and `npm audit` on every push.

---

## 🔐 Security & Boundaries

- **Local-first by default**: Runs without auth for local single-user use (`AUTH_ENABLED=false`). Set `AUTH_ENABLED=true` and a strong `API_AUTH_TOKEN` if exposing beyond localhost.
- **Non-destructive drafts**: Storyboard jobs support `Idempotency-Key`, produce drafts by default, and never overwrite existing shots until you explicitly apply them.
- **Secret hygiene**: API keys live only in local files; logs and error messages redact secrets.
- **Billing red line**: Cloud-billing nodes inside ComfyUI workflows always require explicit confirmation and **cannot** be skipped with "Don't remind me again".

## 🗃️ Backup & Restore

Double-click [`scripts/backup_cinepilot.bat`](scripts/backup_cinepilot.bat) to create a local snapshot with a verified SQLite backup and a copy of `backend/data`. The snapshot is **not encrypted** and may contain LLM API keys, tela credentials, reference images, and generated videos. Keep it on a controlled local drive; do not upload or share it. Old snapshots are not pruned automatically.

```bash
cd backend
.venv/Scripts/python.exe scripts/db_backup.py backup --db cinepilot.db --dir backups
.venv/Scripts/python.exe scripts/db_backup.py verify --file backups/<backup_file>.db
.venv/Scripts/python.exe scripts/db_backup.py restore --file backups/<backup_file>.db --target restore_check.db
```
Restore never overwrites a non-empty database by default (`--overwrite` is required, and a safety backup is made first).
Restore writes to a new target by default. After reviewing it, stop CinePilot before restoring over the live database with `--overwrite`. Restore files under `backend/data` manually from the same snapshot.

## 📚 Documentation

- [Product Requirements (PRD)](docs/PRD.md)
- [API Specification](docs/API_SPEC.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Database Design](docs/DATABASE.md)
- [JSON Schema](docs/SCHEMA.md)
- [Development Plan](docs/DEVELOPMENT_PLAN.md)

## 🚧 Roadmap & Known Limitations

- Online model adapters (Gemini Omni / Seedance / Runway / Kling) provide versioned prompt compilation and offline previews. CinePilot does not host generation, credentials, or billing for these providers; users may configure their own third-party services.
- **Global GPU scheduler** across local engines is still being refined; manually free VRAM when switching between tela and ComfyUI.
- Commercial work focuses on Windows installation, first-run diagnostics, upgrades and rollback, local backup/restore, license review, and paid pilots. A CinePilot hosted edition or multi-tenant SaaS is out of scope. See the [local commercial delivery plan](docs/DEVELOPMENT_PLAN.md).

## 📄 License

Released under the [MIT License](LICENSE). Third-party model weights (LTX-2.5, MiniMax H3, Gemma, etc.) are subject to their own licenses — please review them before commercial use.
