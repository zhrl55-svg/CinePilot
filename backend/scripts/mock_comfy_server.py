"""Standalone mock ComfyUI server for local E2E / browser verification.

Run: python scripts/mock_comfy_server.py --port 18188
Implements /system_stats, /object_info, /queue, /prompt, /history/{id}, /interrupt, /view.
Never executes models; returns a tiny valid WebM/MP4 binary placeholder immediately.
"""
import argparse
import uuid

import uvicorn
from fastapi import FastAPI
from fastapi.responses import Response

# Minimal valid EBML WebM header bytes (sufficient for container identification in tests)
DUMMY_VIDEO = b"\x1a\x45\xdf\xa3" + b"\x00" * 512


def create_app() -> FastAPI:
    app = FastAPI(title="Mock ComfyUI")
    submitted = {}

    @app.get("/system_stats")
    def stats():
        return {"system": {"os": "win32", "comfyui_version": "mock-0.5"}, "devices": [{"name": "Mock GPU 24GB", "vram_total": 25769803776, "vram_free": 21474836480}]}

    @app.get("/object_info")
    def obj_info():
        return {"MiniMaxH3ImageToVideo": {"input": {"required": {"prompt": ["STRING", {}]}}}, "CLIPTextEncode": {"input": {"required": {"text": ["STRING", {}]}}}}

    @app.get("/queue")
    def queue():
        return {"queue_running": [], "queue_pending": []}

    @app.post("/prompt")
    def prompt(body: dict):
        pid = str(uuid.uuid4())
        submitted[pid] = body.get("prompt") or {}
        return {"prompt_id": pid, "number": 1, "node_errors": {}}

    @app.get("/history/{pid}")
    def history(pid: str):
        if pid not in submitted:
            return {}
        return {pid: {"status": {"status_str": "success", "completed": True}, "outputs": {"99": {"videos": [{"filename": "mock_shot_01.webm", "subfolder": "", "type": "output"}]}}}}

    @app.post("/interrupt")
    def interrupt():
        return {}

    @app.post("/queue")
    def q():
        return {}

    @app.get("/view")
    def view(filename: str):
        return Response(content=DUMMY_VIDEO, media_type="video/webm")

    return app


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=18188)
    args = p.parse_args()
    uvicorn.run(create_app(), host="127.0.0.1", port=args.port, log_level="warning")
