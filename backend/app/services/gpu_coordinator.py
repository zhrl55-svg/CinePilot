"""Cross-engine GPU VRAM coordinator for local tela (MiniMax H3) and ComfyUI (LTX-2.x).

Rules:
- Never kills processes (neither CinePilot-managed nor user-owned).
- Only calls each engine's own soft memory-release API (`POST /free` or ComfyUI `POST /free`).
- Refuses (409) to free an engine that is actively running or queuing jobs, unless told to stop jobs explicitly (never stops jobs).
- Auto-prep before submission frees idle VRAM from the OTHER engine so weights never compete for GPU memory.
"""
from __future__ import annotations

import socket
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.services.comfyui import get_client as get_comfy_client
from app.services.tela import get_client as get_tela_client

PREP_RELEASE_WAIT_S = 2.5


def _tcp_reachable(base_url: str, timeout_s: float = 0.6) -> bool:
    """Fast TCP pre-check: loopback connections to a listening service succeed in <10ms.
    Avoids multi-second hangs on machines where TUN/proxy network stacks delay closed-port RSTs."""
    u = urlparse(base_url)
    host = u.hostname or "127.0.0.1"
    port = u.port or (443 if u.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except OSError:
        return False


def _probe_tela(base_url: str | None = None) -> dict[str, Any]:
    client = get_tela_client(base_url, timeout_s=2.0)
    if not _tcp_reachable(client.base_url):
        client.close()
        return {"online": False, "base_url": client.base_url, "vram_loaded": False, "busy": False, "message": "服务端口未监听"}
    try:
        h = client.health(timeout_s=3.0)
        return {
            "online": True, "base_url": client.base_url,
            "vram_loaded": bool(h.get("vram_loaded")),
            "jobs_in_progress": int(h.get("jobs_in_progress") or 0),
            "jobs_queued": int(h.get("jobs_queued") or 0),
            "vram_free_mb": h.get("vram_free_mb"), "vram_total_mb": h.get("vram_total_mb"),
        }
    except Exception as exc:  # noqa: BLE001 - offline is a normal state
        return {"online": False, "base_url": client.base_url, "vram_loaded": False, "busy": False, "message": str(exc)[:120]}
    finally:
        client.close()


def _probe_comfy(base_url: str | None = None) -> dict[str, Any]:
    client = get_comfy_client(base_url, timeout_s=2.0)
    if not _tcp_reachable(client.base_url):
        return {"online": False, "base_url": client.base_url, "vram_loaded": False, "busy": False, "message": "服务端口未监听"}
    try:
        stats = client.system_stats()
        q = client.queue()
        running = len(q.get("queue_running") or [])
        pending = len(q.get("queue_pending") or [])
        devices = stats.get("devices") or []
        dev = devices[0] if devices else {}
        vram_total = dev.get("vram_total")
        vram_free = dev.get("vram_free")
        # models loaded in RAM/VRAM estimate from system_stats devices isn't per-model; treat online as holding context
        return {
            "online": True, "base_url": client.base_url,
            "vram_loaded": True,  # ComfyUI keeps CUDA context + loaded models while server runs
            "jobs_in_progress": running, "jobs_queued": pending,
            "vram_total_mb": round(vram_total / (1024 * 1024)) if isinstance(vram_total, (int, float)) else None,
            "vram_free_mb": round(vram_free / (1024 * 1024)) if isinstance(vram_free, (int, float)) else None,
        }
    except Exception as exc:  # noqa: BLE001
        return {"online": False, "base_url": client.base_url, "vram_loaded": False, "busy": False, "message": str(exc)[:120]}


def gpu_status() -> dict[str, Any]:
    with ThreadPoolExecutor(max_workers=2) as pool:
        ft = pool.submit(_probe_tela)
        fc = pool.submit(_probe_comfy)
        tela, comfy = ft.result(), fc.result()
    for d in (tela, comfy):
        d["busy"] = bool(d.get("jobs_in_progress") or d.get("jobs_queued"))
    return {"tela": tela, "comfyui": comfy}


def _free_tela(base_url: str | None = None) -> tuple[bool, str]:
    info = _probe_tela(base_url)
    if not info["online"]:
        return False, "tela 服务未运行（显存已释放）"
    if info.get("busy"):
        raise ApiError(409, "GPU_ENGINE_BUSY", f"tela 正在执行 {info['jobs_in_progress']} 个生成任务（排队 {info['jobs_queued']} 个），请先等待完成或取消后再切换引擎释放显存。")
    try:
        client = get_tela_client(base_url, timeout_s=15.0)
        try:
            client._request("POST", "/free", timeout_s=15.0)
        finally:
            client.close()
        return True, "已调用 tela /free 释放驻留显存"
    except Exception as exc:  # noqa: BLE001
        return False, f"tela 释放显存失败：{str(exc)[:200]}"


def _free_comfy(base_url: str | None = None) -> tuple[bool, str]:
    info = _probe_comfy(base_url)
    if not info["online"]:
        return False, "ComfyUI 服务未运行（显存已释放）"
    if info.get("busy"):
        raise ApiError(409, "GPU_ENGINE_BUSY", f"ComfyUI 正在执行 {info['jobs_in_progress']} 个任务（排队 {info['jobs_queued']} 个），请先等待完成或取消后再切换引擎释放显存。")
    try:
        client = get_comfy_client(base_url, timeout_s=15.0)
        r = httpx.post(f"{client.base_url}/free", json={"unload_models": True, "free_memory": True}, timeout=15.0)
        r.raise_for_status()
        return True, "已调用 ComfyUI /free（unload_models + free_memory）卸载模型释放显存"
    except httpx.HTTPError as exc:
        return False, f"ComfyUI 释放显存失败：{str(exc)[:200]}"


def free_gpu(db: Session, engine: str = "all") -> dict[str, Any]:
    """Soft-release idle VRAM on tela / comfyui / all (never kills processes, never interrupts running jobs)."""
    out: dict[str, Any] = {"actions": [], "status": None}
    if engine in ("tela", "all"):
        ok, msg = _free_tela()
        out["actions"].append({"engine": "tela", "ok": ok, "message": msg})
    if engine in ("comfyui", "all"):
        ok, msg = _free_comfy()
        out["actions"].append({"engine": "comfyui", "ok": ok, "message": msg})
    out["status"] = gpu_status()
    return out


def prepare_engine_for_job(target_engine: str) -> list[str]:
    """Called automatically before submitting to target_engine: free idle VRAM of the other engine.

    Raises 409 GPU_ENGINE_BUSY if the other engine is actively rendering/queuing jobs, so we never cause an OOM stall.
    """
    notes: list[str] = []
    if target_engine == "tela":
        st = _probe_comfy()
        if st.get("online"):
            ok, msg = _free_comfy()
            notes.append(f"跨引擎显存协调：{msg}")
    elif target_engine == "comfyui":
        st = _probe_tela()
        if st.get("online") and st.get("vram_loaded"):
            ok, msg = _free_tela()
            notes.append(f"跨引擎显存协调：{msg}")
    return notes
