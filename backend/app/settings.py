from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "sqlite:///./cinepilot.db"
    cors_origins: str = "http://localhost:5173"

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

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()


def redact_secret(text: str, secrets: list[str] | None = None) -> str:
    """Ensure API keys never appear in logs, error messages or job error payloads."""
    if not text:
        return text
    candidates = list(secrets or []) + [settings.llm_api_key, settings.api_auth_token]
    out = text
    for sec in candidates:
        if sec and len(sec) >= 4:
            out = out.replace(sec, "***REDACTED***")
    return out
