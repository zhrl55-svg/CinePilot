"""tela (sfumato-ai/tela) local HTTP client for MiniMax-H3 video generation.

tela serve exposes an OpenAI-style asynchronous video API on 127.0.0.1:8765:
  GET  /health, GET /v1/models
  POST /v1/videos            -> 202 {"id": "vid_...", "status": "queued"}
  GET  /v1/videos/{id}       -> {"status": "queued|in_progress|completed|failed", "progress": 0..100, "error": {...}}
  GET  /v1/videos/{id}/content -> mp4 bytes
  DELETE /v1/videos/{id}     -> drop job record + temp mp4
  POST /free                 -> unload VRAM (keeps the listener)
Every /v1/* and /free call needs `Authorization: Bearer <api key>`.

Local loopback calls bypass system proxies (trust_env=False): a corporate/sandbox
HTTP_PROXY must never intercept 127.0.0.1 traffic.
"""
from __future__ import annotations

from typing import Any

import httpx

from app.settings import tela_api_key_value


class TelaClient:
    def __init__(self, base_url: str, api_key: str | None = None, timeout_s: float = 10.0):
        self.base_url = (base_url or "http://127.0.0.1:8765").strip().rstrip("/")
        if "://" not in self.base_url:
            self.base_url = "http://" + self.base_url
        self.api_key = (api_key if api_key is not None else tela_api_key_value()) or ""
        self.timeout_s = timeout_s
        self._client = httpx.Client(base_url=self.base_url, timeout=timeout_s, trust_env=False)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> TelaClient:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    def _request(self, method: str, path: str, *, json_body: Any = None, timeout_s: float | None = None) -> httpx.Response:
        try:
            r = self._client.request(
                method, path, json=json_body, headers=self._headers(),
                timeout=timeout_s or self.timeout_s,
            )
        except httpx.HTTPError as exc:
            raise TelaError(f"无法连接 tela 服务 {self.base_url}：{str(exc)[:200]}") from exc
        if r.status_code >= 400:
            detail = ""
            try:
                body = r.json()
                err = body.get("error") if isinstance(body, dict) else None
                if isinstance(err, dict):
                    detail = f"{err.get('code', '')} {err.get('message', '')}".strip()
                else:
                    detail = str(body)[:300]
            except Exception:
                detail = r.text[:300]
            raise TelaError(f"tela HTTP {r.status_code}（{method} {path}）：{detail}", status_code=r.status_code, detail=detail)
        return r

    # --- API ---
    def health(self, timeout_s: float | None = None) -> dict:
        return self._request("GET", "/health", timeout_s=timeout_s).json()

    def models(self) -> list[dict]:
        data = self._request("GET", "/v1/models").json()
        return list(data.get("data") or []) if isinstance(data, dict) else []

    def create_video(self, payload: dict) -> dict:
        return self._request("POST", "/v1/videos", json_body=payload, timeout_s=30.0).json()

    def get_video(self, video_id: str) -> dict:
        return self._request("GET", f"/v1/videos/{video_id}").json()

    def download_content(self, video_id: str) -> bytes:
        return self._request("GET", f"/v1/videos/{video_id}/content", timeout_s=120.0).content

    def delete_video(self, video_id: str) -> None:
        self._request("DELETE", f"/v1/videos/{video_id}", timeout_s=15.0)

    def free(self) -> dict:
        return self._request("POST", "/free", timeout_s=60.0).json()


class TelaError(Exception):
    def __init__(self, message: str, status_code: int | None = None, detail: str = ""):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.detail = detail
