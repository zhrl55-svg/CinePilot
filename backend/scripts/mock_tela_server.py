"""Standalone mock tela serve for local UI / API verification without GPU.

Run: python scripts/mock_tela_server.py --port 18765 --api-key test-key
Implements /health, /v1/models, POST /v1/videos, GET /v1/videos/{id}, GET /v1/videos/{id}/content,
DELETE /v1/videos/{id}, POST /free. Returns a tiny placeholder mp4 after a couple of polls.
"""
import argparse
import uuid

import uvicorn
from fastapi import FastAPI, Header
from fastapi.responses import JSONResponse, Response

DUMMY_MP4 = b"\x00\x00\x00\x18ftypmp42" + b"mock-tela" * 64


def create_app(api_key: str = "") -> FastAPI:
    app = FastAPI(title="Mock tela serve")
    jobs: dict[str, dict] = {}

    def ok(authorization: str | None) -> bool:
        return not api_key or authorization == f"Bearer {api_key}"

    def unauth():
        return JSONResponse({"error": {"code": "invalid_api_key", "message": "Unauthorized"}}, status_code=401)

    @app.get("/health")
    def health():
        return {
            "ok": True, "ready": True, "status": "ok", "version": "0.5.26-mock", "gpu": "Mock RTX 3060",
            "vram_loaded": bool(jobs), "vram_free_mb": 11253, "vram_total_mb": 12287,
            "jobs_in_progress": 0, "jobs_queued": 0, "renders": len(jobs), "idle_unload_seconds": 900,
        }

    @app.get("/v1/models")
    def models(authorization: str | None = Header(default=None)):
        if not ok(authorization):
            return unauth()
        return {"object": "list", "data": [
            {"id": "minimax-h3-fl2va-int4.safetensors", "format": "INT4"},
            {"id": "minimax-h3-ref2va-int4.safetensors", "format": "INT4"},
        ]}

    @app.post("/v1/videos", status_code=202)
    def create_video(body: dict, authorization: str | None = Header(default=None)):
        if not ok(authorization):
            return unauth()
        vid = "vid_mock_" + uuid.uuid4().hex[:8]
        jobs[vid] = {"polls": 0, "body": body}
        return {"id": vid, "status": "queued", "progress": 0}

    @app.get("/v1/videos/{vid}")
    def get_video(vid: str, authorization: str | None = Header(default=None)):
        if not ok(authorization):
            return unauth()
        j = jobs.get(vid)
        if not j:
            return JSONResponse({"error": {"code": "not_found", "message": "no such video"}}, status_code=404)
        j["polls"] += 1
        if j["polls"] < 3:
            return {"id": vid, "status": "in_progress", "progress": 40}
        return {"id": vid, "status": "completed", "progress": 100}

    @app.get("/v1/videos/{vid}/content")
    def content(vid: str, authorization: str | None = Header(default=None)):
        if not ok(authorization):
            return unauth()
        return Response(content=DUMMY_MP4, media_type="video/mp4")

    @app.delete("/v1/videos/{vid}")
    def delete_video(vid: str, authorization: str | None = Header(default=None)):
        if not ok(authorization):
            return unauth()
        jobs.pop(vid, None)
        return {"ok": True}

    @app.post("/free")
    def free(authorization: str | None = Header(default=None)):
        if not ok(authorization):
            return unauth()
        return {"ok": True}

    return app


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=18765)
    p.add_argument("--api-key", default="test-key")
    args = p.parse_args()
    uvicorn.run(create_app(args.api_key), host="127.0.0.1", port=args.port, log_level="warning")
