from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "sqlite:///./cinepilot.db"
    cors_origins: str = "http://localhost:5173"

    support_email: str = ""

    # Local-first security defaults: single-user local mode keeps auth off and allows normal editing.
    auth_enabled: bool = False
    api_auth_token: str = ""
    rate_limit_enabled: bool = True
    rate_limit_per_minute: int = 600
    max_body_bytes: int = 2 * 1024 * 1024  # 2 MiB request cap; script schema separately enforces 100 KB

    # LLM planner: defaults to deterministic local mock; never calls network unless explicitly configured.
    llm_provider: str = "mock"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout_s: float = 30.0
    llm_max_retries: int = 2
    storyboard_inline_jobs: bool = True  # run jobs inline after 202 enqueue; false keeps them queued until POST /jobs/{id}/run

    # Local ComfyUI connection (F012) — never auto-submits; explicit user click required.
    comfyui_base_url: str = "http://127.0.0.1:8188"
    comfyui_timeout_s: float = 10.0
    comfyui_output_dir: str = "data/comfyui_outputs"
    # Headless background ComfyUI service launch settings (leave blank for auto-detection)
    comfyui_install_dir: str = ""       # e.g. D:\Comfy-Desktop\ComfyUI-Installs\comfyui (2)\ComfyUI
    comfyui_workflows_dir: str = ""     # optional user workflow directory to scan
    comfyui_image_workflow_path: str = "" # optional selected local image generation workflow JSON
    comfyui_python_path: str = ""       # defaults to <install_dir>\.venv\Scripts\python.exe
    comfyui_extra_model_paths: str = "" # comma-separated extra_model_paths.yaml files
    comfyui_input_dir: str = ""
    comfyui_output_dir_native: str = "" # native ComfyUI --output-directory (optional)
    comfyui_launch_extra_args: str = ""
    comfyui_start_timeout_s: float = 180.0

    # Local tela (sfumato-ai/tela) MiniMax-H3 HTTP service (OpenAI-style /v1/videos).
    # CinePilot starts `tela serve` on demand in the background (hidden window) and can stop it again.
    tela_base_url: str = "http://127.0.0.1:8765"
    tela_timeout_s: float = 10.0
    tela_output_dir: str = "data/tela_outputs"
    tela_exe_path: str = ""            # default: auto-detect tela.exe (PATH, %LOCALAPPDATA%\tela\bin, D:/tela)
    tela_install_dir: str = ""          # selected installation root; used to find tela.exe and model folders
    tela_api_key: str = ""             # inline key (optional); prefer tela_api_key_file
    tela_api_key_file: str = ""        # default: auto-detect D:/tela/serve/api.key, else generated under data/
    tela_models_dir: str = ""          # default: TELA_MODELS env or D:/tela/models
    tela_cache_dir: str = ""           # default: TELA_CACHE env or <models_dir>/../cache
    tela_ram_budget: str = "6gb"       # measured on this machine (RTX 3060 12GB / 32GB host): 4gb can trip "memory admission denied" on small canvases (owned=4.29GB shortfall 5MB); 6gb runs 640x352 @73f stably (~40s); 12gb/8gb can trip decode headroom guard
    tela_idle_unload_seconds: int = 900
    tela_start_timeout_s: float = 90.0
    tela_auto_start: bool = True       # start serve automatically on submit when offline
    tela_serve_extra_args: str = ""    # appended to the `tela serve` command line
    tela_allow_local_paths: bool = True

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()


def tela_api_key_value() -> str:
    """Resolve the tela serve API key: env/settings inline value, then key file, then default locations."""
    if settings.tela_api_key:
        return settings.tela_api_key.strip()
    candidates: list[Path] = []
    if settings.tela_api_key_file:
        candidates.append(Path(settings.tela_api_key_file).expanduser())
    candidates += [
        Path(__file__).resolve().parents[1] / "data" / "tela_api.key",
        Path("D:/tela/serve/api.key"),
    ]
    for p in candidates:
        try:
            if p.is_file():
                v = p.read_text(encoding="utf-8").strip()
                if v:
                    return v
        except OSError:
            continue
    return ""


def redact_secret(text: str, secrets: list[str] | None = None) -> str:
    """Ensure API keys never appear in logs, error messages or job error payloads."""
    if not text:
        return text
    candidates = list(secrets or []) + [settings.llm_api_key, settings.api_auth_token, settings.tela_api_key, tela_api_key_value()]
    out = text
    for sec in candidates:
        if sec and len(sec) >= 4:
            out = out.replace(sec, "***REDACTED***")
    return out
