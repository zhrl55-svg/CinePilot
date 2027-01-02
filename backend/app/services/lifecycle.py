"""Graceful shutdown coordination for the local CinePilot server."""
import os
import threading

from sqlalchemy import func, select

from app.db.base import SessionLocal
from app.db.models import AIJob, AssetImageGenerationJob, ComfyJob, TelaJob

_lock = threading.Lock()
_server = None
_requested = False


def bind_server(server) -> None:
    global _server
    _server = server


def shutdown_state() -> dict:
    return {"available": _server is not None, "requested": _requested, "pid": os.getpid()}


def active_work() -> dict[str, int]:
    from app.services.tela_updates import latest_tela_update_job

    counts = {}
    with SessionLocal() as db:
        for label, model in (("AI 任务", AIJob), ("图片生成", AssetImageGenerationJob),
                             ("ComfyUI", ComfyJob), ("Tela", TelaJob)):
            count = db.scalar(select(func.count()).select_from(model).where(model.status.in_(("queued", "running", "submitted", "processing"))))
            if count:
                counts[label] = count
    if latest_tela_update_job().get("status") in ("queued", "running"):
        counts["Tela 更新"] = 1
    return counts


def prepare_shutdown() -> dict:
    global _requested
    with _lock:
        if _server is None:
            return {"error": "当前后端未使用 CinePilot 启动器，请通过启动脚本重新启动后使用正常退出。"}
        if _requested:
            return {"requested": True}
        counts = active_work()
        if counts:
            return {"error": "仍有任务正在处理，请等待完成后退出。", "active": counts}
        _requested = True
        return {"requested": True}


def signal_shutdown() -> None:
    if _server is not None:
        _server.should_exit = True


def shutdown_managed_services() -> None:
    """Stop only idle services owned by this instance after a manual request."""
    if not _requested:
        return
    import logging
    from app.services import comfyui_process, tela

    for service in (comfyui_process, tela):
        for item in service.managed_status().get("managed_processes", []):
            try:
                service.stop_background(pid=item["pid"])
            except Exception:
                logging.getLogger(__name__).exception("停止托管引擎失败")
