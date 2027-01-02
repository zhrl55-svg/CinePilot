"""Local tela (sfumato-ai/tela) MiniMax-H3 orchestration service.

Mirrors the ComfyUI integration (F012) for the tela HTTP service:
- status / on-demand headless background start & stop (only PIDs spawned by this backend)
- shot -> MiniMax-H3 request building (T2VA text-to-video or Ref2VA reference-to-video)
- preflight validation before spending GPU time
- async job tracking: POST /v1/videos -> poll -> download mp4 into data/tela_outputs/<project>/<job>/
"""
from __future__ import annotations

import os
import random
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.tela import TelaClient, TelaError
from app.api.errors import ApiError
from app.db.models import Character, ModelCapabilityEvidence, ModelVersion, Project, Scene, Shot, TelaJob
from app.image_limits import MAX_IMAGE_BYTES
from app.settings import redact_secret, settings, tela_api_key_value

# Verified on RTX 3060 12GB (sm_86) with tela 0.5.26 + MiniMax-H3 INT4 + AnyFlow2 4-step LoRA (2026-12-21/30).
T2V_MODEL = "minimax-h3-fl2va-int4.safetensors"
REF_MODEL = "minimax-h3-ref2va-int4.safetensors"
T2V_LORA = "anyflow2_h3_t2va_33b_4step_bf16.safetensors"
REF_LORA = "anyflow2_h3_ref2va_33b_4step_bf16.safetensors"
T2V_PRESET = "anyflow2-t2va"

# 16:9 / 9:16 / 1:1 canvases as multiples of 32 (tela H3 requirement), ~0.95 MP like the tested 736x1312.
ASPECT_SIZES = {"16:9": "1312x736", "9:16": "736x1312", "1:1": "1024x1024"}
# H3 frame grid is 17k+5 at 24 fps. Measured on this machine: 5 and 22 frames fail at mp4 muxing
# ("ffmpeg ... broken pipe"); 73 frames (3.04 s) works. Enforce >= 73.
MIN_FRAMES = 73
MAX_FRAMES = 651
REF_SIZE_SUFFIX = ":0.92mp"

_LOCK = threading.Lock()
_MANAGED: dict[int, dict] = {}
_LOG_HANDLES: dict[int, object] = {}


def _out_root() -> Path:
    return Path(settings.tela_output_dir or "data/tela_outputs")


def default_output_dir() -> str:
    """Absolute default folder where downloaded tela videos are stored."""
    try:
        return str(_out_root().resolve())
    except OSError:
        return str(_out_root())


def resolve_output_dir(raw: str | None) -> Path | None:
    """Validate/normalize a user-chosen output folder. Empty/None -> backend default (returns None)."""
    if raw is None or not str(raw).strip():
        return None
    text = str(raw).strip().strip('"').strip("'")
    p = Path(text).expanduser()
    if not p.is_absolute():
        raise ApiError(400, "INVALID_OUTPUT_DIR", "视频输出路径必须是绝对路径，例如 D:/tela_outputs")
    if len(str(p)) > 480:
        raise ApiError(400, "INVALID_OUTPUT_DIR", "视频输出路径过长")
    if p.exists() and not p.is_dir():
        raise ApiError(400, "INVALID_OUTPUT_DIR", "视频输出路径指向的是文件而不是文件夹")
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ApiError(400, "INVALID_OUTPUT_DIR", f"无法创建或写入视频输出路径：{str(exc)[:200]}") from exc
    return p.resolve()


_PICK_DIR_SCRIPT = (
    "import tkinter as tk\n"
    "from tkinter import filedialog\n"
    "root = tk.Tk()\n"
    "root.withdraw()\n"
    "try:\n"
    "    root.attributes('-topmost', True)\n"
    "except Exception:\n"
    "    pass\n"
    "path = filedialog.askdirectory(parent=root, title='选择视频输出路径', mustexist=False)\n"
    "print(path or '')\n"
)


def pick_output_dir_dialog() -> str:
    """Open a native folder picker on this machine (the backend runs locally on the user's PC)."""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _PICK_DIR_SCRIPT],
            capture_output=True, text=True, encoding="utf-8", timeout=600,
            creationflags=creationflags, env=env,
        )
    except Exception as exc:
        raise ApiError(501, "PICKER_UNAVAILABLE", f"无法打开文件夹选择窗口：{str(exc)[:200]}") from exc
    if proc.returncode != 0:
        raise ApiError(501, "PICKER_UNAVAILABLE", f"无法打开文件夹选择窗口：{(proc.stderr or '').strip()[:200]}")
    return (proc.stdout or "").strip()


def _backend_data_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "data"


def get_client(base_url: str | None = None, timeout_s: float | None = None) -> TelaClient:
    return TelaClient(
        base_url or settings.tela_base_url or "http://127.0.0.1:8765",
        timeout_s=timeout_s or settings.tela_timeout_s,
    )


# --- local installation / launch plan ---------------------------------------


def find_tela_exe() -> Path | None:
    if settings.tela_exe_path:
        p = Path(settings.tela_exe_path).expanduser()
        if p.is_file():
            return p.resolve()
    names = ["tela.exe", "tela"] if os.name == "nt" else ["tela"]
    candidates: list[Path] = []
    if settings.tela_install_dir:
        root = Path(settings.tela_install_dir).expanduser()
        candidates.extend(root / n for n in names)
        candidates.extend(root / "bin" / n for n in names)
    w = shutil.which("tela")
    if w:
        candidates.append(Path(w))
    local = os.environ.get("LOCALAPPDATA")
    if local:
        for n in names:
            candidates.append(Path(local) / "tela" / "bin" / n)
    for n in names:
        candidates += [Path.home() / "AppData/Local/tela/bin" / n, Path("D:/tela") / n, Path("D:/tela/bin") / n]
    for c in candidates:
        if c.is_file():
            return c.resolve()
    return None


def resolve_models_dir() -> Path:
    configured = settings.tela_models_dir or os.environ.get("TELA_MODELS")
    if configured:
        return Path(configured).expanduser()
    candidates = []
    if settings.tela_install_dir:
        candidates.append(Path(settings.tela_install_dir).expanduser() / "models")
    candidates.append(Path("D:/tela/models"))
    return next((path for path in candidates if path.is_dir()), candidates[0])


def resolve_cache_dir() -> Path:
    raw = settings.tela_cache_dir or os.environ.get("TELA_CACHE")
    if raw:
        return Path(raw).expanduser()
    m = resolve_models_dir()
    return (m.parent / "cache") if m.name == "models" else _backend_data_dir() / "tela_cache"


def resolve_api_key_source() -> tuple[str, str]:
    """Return ("inline"|"file", value) for `tela serve --api-key` / `--api-key-file`."""
    if settings.tela_api_key:
        return "inline", settings.tela_api_key.strip()
    candidates: list[Path] = []
    if settings.tela_api_key_file:
        candidates.append(Path(settings.tela_api_key_file).expanduser())
    candidates.append(_backend_data_dir() / "tela_api.key")
    candidates.append(Path("D:/tela/serve/api.key"))
    for p in candidates:
        try:
            if p.is_file():
                v = p.read_text(encoding="utf-8").strip()
                if v:
                    return "file", str(p.resolve())
        except OSError:
            continue
    # Generate a fresh key file so the local API is never left unauthenticated.
    p = _backend_data_dir() / "tela_api.key"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(secrets.token_hex(24), encoding="utf-8")
    return "file", str(p.resolve())


def build_launch_plan(base_url: str | None = None, extra_args: list[str] | None = None) -> dict:
    exe = find_tela_exe()
    if not exe:
        raise ApiError(404, "TELA_NOT_INSTALLED", "未找到 tela 可执行文件（tela.exe）。请安装 sfumato-ai/tela 或在 .env 设置 TELA_EXE_PATH。")
    models_dir = resolve_models_dir()
    if not models_dir.is_dir():
        raise ApiError(422, "TELA_MODELS_MISSING", f"tela 模型目录不存在：{models_dir}。请设置 TELA_MODELS_DIR 或先下载 MiniMax-H3 INT4 权重。")
    url = (base_url or settings.tela_base_url or "http://127.0.0.1:8765").strip().rstrip("/")
    parsed = urlparse(url if "://" in url else f"http://{url}")
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8765

    key_mode, key_value = resolve_api_key_source()
    out_root = _out_root().resolve()
    work_dir = out_root.parent / "tela_work"
    work_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = resolve_cache_dir()

    cmd = [
        str(exe), "serve",
        "--listen", f"{host}:{port}",
        "--allow-local-paths" if settings.tela_allow_local_paths else "--allow-local-paths=off",
        "--work-dir", str(work_dir),
        "--idle-unload-seconds", str(int(settings.tela_idle_unload_seconds)),
        "--max-body-mb", "512",
        "--ram-budget", settings.tela_ram_budget,
        "--no-preload-codecs",
        "--start-free",
        "--preset", T2V_PRESET,
        "--checkpoint", T2V_MODEL,
        "--lora", "none",
        "--lora", f"{T2V_LORA}:1.0:branch",
        "--spark", "on",
    ]
    if key_mode == "file":
        cmd += ["--api-key-file", key_value]
    else:
        cmd += ["--api-key", key_value]
    if settings.tela_serve_extra_args:
        import shlex
        cmd += shlex.split(settings.tela_serve_extra_args, posix=False)
    if extra_args:
        # Keep the RAM budget unambiguous when callers supply an override.
        args = list(extra_args)
        for index, arg in enumerate(args):
            if arg == "--ram-budget" and index + 1 < len(args):
                budget_index = cmd.index("--ram-budget")
                cmd[budget_index + 1] = args[index + 1]
                del args[index:index + 2]
                break
            if arg.startswith("--ram-budget="):
                budget_index = cmd.index("--ram-budget")
                cmd[budget_index + 1] = arg.split("=", 1)[1]
                del args[index]
                break
        cmd += [arg for arg in args if arg != "--no-preload-codecs"]

    env = dict(os.environ)
    env["TELA_MODELS"] = str(models_dir)
    env["TELA_CACHE"] = str(cache_dir)
    env["TELA_SPILL_DIR"] = str(cache_dir / "spill")
    env["TELA_OUTPUT_DIR"] = str(out_root)

    return {
        "exe": str(exe),
        "models_dir": str(models_dir),
        "base_url": f"http://{host}:{port}" if parsed.scheme != "https" else url,
        "host": host, "port": port,
        "command": cmd,
        "env": env,
        "cwd": str(Path.cwd()),
        "work_dir": str(work_dir),
        "log_dir": str(out_root.parent / "logs"),
    }


def _is_pid_alive(pid: int) -> bool:
    try:
        import psutil  # type: ignore
        return psutil.pid_exists(pid)
    except ImportError:
        if os.name == "nt":
            r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=5)
            return str(pid) in r.stdout
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False


def managed_status(base_url: str | None = None) -> dict:
    alive_items = []
    with _LOCK:
        for pid in list(_MANAGED.keys()):
            meta = _MANAGED[pid]
            proc: subprocess.Popen | None = meta.get("process")
            running = proc.poll() is None if proc is not None else _is_pid_alive(pid)
            if not running:
                h = _LOG_HANDLES.pop(pid, None)
                if h is not None:
                    try:
                        h.close()
                    except Exception:
                        pass
                _MANAGED.pop(pid, None)
                continue
            alive_items.append({k: v for k, v in meta.items() if k != "process"})
    target_url = (base_url or "").rstrip("/")
    matched = None
    if target_url:
        matched = next((m for m in alive_items if m["base_url"].rstrip("/") == target_url), None)
    elif alive_items:
        matched = alive_items[0]
    return {"managed_running": matched is not None, "managed_process": matched, "managed_processes": alive_items}


def _log_file_for(port: int) -> tuple[Path, object]:
    log_dir = _out_root().resolve().parent / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    p = (log_dir / f"tela-serve-{port}-{ts}.log").resolve()
    return p, open(p, "a", encoding="utf-8", buffering=1)


def tail_log(log_path: str, max_lines: int = 40) -> list[str]:
    p = Path(log_path)
    if not p.is_file():
        return []
    try:
        return p.read_text(encoding="utf-8", errors="replace").splitlines()[-max_lines:]
    except Exception:
        return []


def get_status(base_url: str | None = None) -> dict:
    url = (base_url or settings.tela_base_url or "http://127.0.0.1:8765").strip().rstrip("/")
    ms = managed_status(url)
    mp = ms.get("managed_process")
    src = "cinepilot_managed" if mp else "external"
    exe = find_tela_exe()
    paths = {
        "tela_exe": str(exe) if exe else None,
        "tela_exe_found": exe is not None,
        "models_dir": str(resolve_models_dir()),
        "models_dir_found": resolve_models_dir().is_dir(),
        "api_key_configured": bool(tela_api_key_value()),
    }
    client = TelaClient(url, timeout_s=4.0)
    try:
        h = client.health(timeout_s=4.0)
        models: list[str] = []
        try:
            models = [str(m.get("id")) for m in client.models() if isinstance(m, dict)]
        except Exception:
            pass
        return {
            "online": True, "ready": bool(h.get("ready")), "base_url": client.base_url,
            "source": src if mp else "external",
            "managed_pid": mp["pid"] if mp else None,
            "version": h.get("version"),
            "gpu": h.get("gpu"),
            "vram_loaded": h.get("vram_loaded"),
            "vram_free_mb": h.get("vram_free_mb"),
            "vram_total_mb": h.get("vram_total_mb"),
            "jobs_in_progress": h.get("jobs_in_progress", 0),
            "jobs_queued": h.get("jobs_queued", 0),
            "renders": h.get("renders", 0),
            "idle_unload_seconds": h.get("idle_unload_seconds"),
            "models": models,
            "paths": paths,
            "message": (
                f"已连接到由 CinePilot 拉起的后台 tela serve（PID {mp['pid']}）" if mp else "已连接到外部已运行的 tela serve"
            ) + ("；权重已卸载，将在下一个任务时懒加载" if not h.get("vram_loaded") else "；权重已加载"),
        }
    except Exception as exc:
        return {
            "online": False, "ready": False, "base_url": client.base_url, "source": "offline",
            "managed_pid": None, "models": [], "paths": paths,
            "message": f"未连接到 tela 服务（{client.base_url}）。可点击「后台启动 tela serve（无窗口）」按需拉起；提交任务时也会自动启动。",
            "error_detail": redact_secret(str(exc)[:200]),
        }
    finally:
        client.close()


def _wait_until_ready(pid: int, base_url: str, timeout_s: float | None = None) -> dict:
    deadline = time.monotonic() + (timeout_s or settings.tela_start_timeout_s or 90.0)
    with _LOCK:
        meta = _MANAGED.get(pid, {})
        log_path = meta.get("log_path", "")
    client = TelaClient(base_url, timeout_s=2.0)
    try:
        while time.monotonic() < deadline:
            with _LOCK:
                proc: subprocess.Popen | None = _MANAGED.get(pid, {}).get("process")
            if proc is not None and proc.poll() is not None:
                return {
                    "started": False, "online": False, "managed": False, "pid": pid, "log_path": log_path,
                    "log_tail": tail_log(log_path, 40),
                    "message": f"tela serve 后台进程已提前退出（退出码 {proc.returncode}）。请查看启动日志定位原因。",
                }
            try:
                h = client.health(timeout_s=2.0)
                if h.get("ready"):
                    return {
                        "started": True, "already_running": False, "online": True, "managed": True,
                        "source": "cinepilot_managed", "pid": pid, "base_url": base_url, "log_path": log_path,
                        "log_tail": tail_log(log_path, 15),
                        "message": f"CinePilot 已在后台无界面启动 tela serve（PID {pid}，{base_url}）。权重将在第一个任务到来时懒加载。",
                    }
            except Exception:
                pass
            time.sleep(0.5)
    finally:
        client.close()
    return {
        "started": True, "online": False, "managed": True, "pid": pid, "base_url": base_url, "log_path": log_path,
        "log_tail": tail_log(log_path, 40),
        "message": f"已后台拉起 tela serve（PID {pid}），但在 {int(timeout_s or settings.tela_start_timeout_s)} 秒内尚未就绪，请稍后刷新状态。",
    }


def start_background(base_url: str | None = None, extra_args: list[str] | None = None, timeout_s: float | None = None) -> dict:
    target = (base_url or settings.tela_base_url or "http://127.0.0.1:8765").strip().rstrip("/")
    # Reuse an already-running service (external or managed) instead of spawning a duplicate.
    probe = TelaClient(target, timeout_s=3.0)
    try:
        h = probe.health(timeout_s=3.0)
        if h.get("ready"):
            ms = managed_status(target)
            mp = ms.get("managed_process")
            return {
                "started": False, "already_running": True, "managed": bool(mp), "source": "cinepilot_managed" if mp else "external",
                "online": True, "base_url": target, "pid": mp["pid"] if mp else None,
                "message": "tela serve 已在运行，直接复用。" if mp else f"{target} 已有外部运行的 tela 服务，直接复用（不会登记为 CinePilot 托管进程）。",
            }
    except Exception:
        pass
    finally:
        probe.close()

    with _LOCK:
        for pid, meta in list(_MANAGED.items()):
            if meta["base_url"].rstrip("/") == target and meta["process"].poll() is None:
                existing_pid = pid
                break
        else:
            existing_pid = None
    if existing_pid is not None:
        return _wait_until_ready(existing_pid, target, timeout_s=timeout_s)

    plan = build_launch_plan(base_url=target, extra_args=extra_args)
    Path(plan["log_dir"]).mkdir(parents=True, exist_ok=True)
    log_path, fh = _log_file_for(plan["port"])
    fh.write(f"=== CinePilot tela serve launch at {datetime.now(UTC).isoformat()} ===\n")
    fh.write("CMD: " + " ".join(f'"{c}"' if " " in c else c for c in plan["command"]) + "\n\n")
    fh.flush()

    creationflags = 0
    startupinfo = None
    if os.name == "nt":
        creationflags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        startupinfo = subprocess.STARTUPINFO()  # type: ignore[attr-defined]
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW  # type: ignore[attr-defined]
    try:
        proc = subprocess.Popen(
            plan["command"], cwd=plan["cwd"], env=plan["env"], stdin=subprocess.DEVNULL,
            stdout=fh, stderr=subprocess.STDOUT, creationflags=creationflags, startupinfo=startupinfo, close_fds=True,
        )
    except Exception as exc:
        fh.close()
        raise ApiError(500, "TELA_LAUNCH_FAILED", f"后台启动 tela serve 失败：{exc}") from exc

    with _LOCK:
        _MANAGED[proc.pid] = {
            "pid": proc.pid, "base_url": plan["base_url"], "command": plan["command"],
            "started_at": datetime.now(UTC).isoformat(), "log_path": str(log_path),
            "process": proc,
        }
        _LOG_HANDLES[proc.pid] = fh
    return _wait_until_ready(proc.pid, plan["base_url"], timeout_s=timeout_s)


def stop_background(base_url: str | None = None, pid: int | None = None, timeout_s: float = 25.0) -> dict:
    """Stop ONLY a tela serve process spawned by this CinePilot instance."""
    target = (base_url or settings.tela_base_url or "http://127.0.0.1:8765").strip().rstrip("/")
    to_stop: list[int] = []
    with _LOCK:
        for p_id, meta in _MANAGED.items():
            if pid is not None and p_id != pid:
                continue
            if pid is None and meta["base_url"].rstrip("/") != target:
                continue
            proc: subprocess.Popen | None = meta.get("process")
            if proc is not None and proc.poll() is None:
                to_stop.append(p_id)
            elif pid is not None:
                raise ApiError(409, "TELA_NOT_MANAGED", f"进程 {pid} 不是由当前 CinePilot 拉起的 tela serve 进程，拒绝停止。")
        if pid is not None and not to_stop:
            raise ApiError(409, "TELA_NOT_MANAGED", f"进程 {pid} 不在 CinePilot 托管列表中，绝不停止外部进程。")

    stopped: list[int] = []
    for p_id in to_stop:
        with _LOCK:
            proc = _MANAGED[p_id]["process"]
        try:
            proc.terminate()
            try:
                proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
            stopped.append(p_id)
        except Exception as exc:
            raise ApiError(500, "TELA_STOP_FAILED", f"停止 tela serve (PID {p_id}) 失败：{exc}") from exc
        finally:
            with _LOCK:
                _MANAGED.pop(p_id, None)
                h = _LOG_HANDLES.pop(p_id, None)
                if h is not None:
                    try:
                        h.close()
                    except Exception:
                        pass
    return {
        "stopped_pids": stopped,
        "message": f"已停止由 CinePilot 拉起的 tela serve 进程：{stopped}" if stopped else "当前没有可停止的 CinePilot 托管 tela serve 进程（外部启动的进程不会被关闭）。",
    }


def logs_for_managed(base_url: str | None = None) -> dict:
    ms = managed_status(base_url)
    mp = ms.get("managed_process")
    if not mp:
        return {"managed_running": False, "lines": []}
    return {"managed_running": True, "pid": mp["pid"], "log_path": mp["log_path"], "lines": tail_log(mp["log_path"], 80)}


# --- request building --------------------------------------------------------


def compute_h3_frames(duration_ms: int) -> tuple[int, str]:
    """Convert a shot duration to MiniMax-H3 frames (24 fps, 17k+5 grid), clamped to the verified minimum."""
    seconds = max(1.0, duration_ms / 1000.0)
    raw = max(5, round(seconds * 24))
    frames = raw + ((5 - (raw % 17)) % 17)
    note = ""
    if frames < MIN_FRAMES:
        note = f"镜头 {duration_ms / 1000:.1f}s 换算为 {frames} 帧，低于实测可用下限 {MIN_FRAMES} 帧（5/22 帧 mp4 封装会失败），已自动提升为 {MIN_FRAMES} 帧（3.0s）。"
        frames = MIN_FRAMES
    if frames > MAX_FRAMES:
        frames = MAX_FRAMES
        note = f"帧数超过单次上限，已截断为 {MAX_FRAMES} 帧。"
    return frames, note


def validate_size(size: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d{2,4})\s*[xX×]\s*(\d{2,4})\s*", size or "")
    if not m:
        raise ApiError(422, "TELA_INVALID_SIZE", f"尺寸格式无效：{size!r}，应为 宽x高（如 1312x736）")
    w, h = int(m.group(1)), int(m.group(2))
    if not (256 <= w <= 8192 and 256 <= h <= 8192) or w % 32 or h % 32:
        raise ApiError(422, "TELA_INVALID_SIZE", f"tela H3 要求宽高为 32 的倍数且在 256~8192 之间，当前 {w}x{h} 不合规。")
    return w, h


def validate_frames(frames: Any) -> int:
    try:
        f = int(frames)
    except (TypeError, ValueError) as exc:
        raise ApiError(422, "TELA_INVALID_FRAMES", f"帧数无效：{frames!r}") from exc
    if f < 5 or (f - 5) % 17 != 0:
        raise ApiError(422, "TELA_INVALID_FRAMES", f"tela H3 帧数必须为 17k+5（如 73、90、107、124、141…），当前 {f} 不合规。")
    if f < MIN_FRAMES:
        raise ApiError(422, "TELA_INVALID_FRAMES", f"帧数 {f} 低于实测可用下限 {MIN_FRAMES}（5/22 帧在 mp4 封装阶段会失败），请使用 73 帧及以上。")
    if f > MAX_FRAMES:
        raise ApiError(422, "TELA_INVALID_FRAMES", f"帧数 {f} 超过单次上限 {MAX_FRAMES}。")
    return f


def _split_refs(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = [x.strip() for x in re.split(r"[\r\n,;]+", raw) if x.strip()]
    elif isinstance(raw, (list, tuple)):
        items = [str(x).strip() for x in raw if str(x).strip()]
    else:
        raise ApiError(422, "VALIDATION_ERROR", "refs 应为参考图路径列表或每行一个路径的文本")
    return items


_SIZE_SUFFIX_RE = re.compile(r":(?:0?\.\d+mp|\d+(?:\.\d+)?mp|\d+x\d+|match|max|prompt)$", re.I)


def _normalize_ref(path_raw: str) -> str:
    raw = path_raw.strip()
    suffix = ""
    m = _SIZE_SUFFIX_RE.search(raw)
    if m and not (len(raw) > 2 and raw[1] == ":" and m.start() <= 1):  # don't treat "D:" drive colon as suffix
        suffix = raw[m.start():]
        raw = raw[:m.start()]
    p = Path(raw).expanduser()
    if not p.is_file():
        raise ApiError(422, "TELA_REF_NOT_FOUND", f"参考图不存在：{raw}")
    if p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
        raise ApiError(422, "TELA_REF_UNSUPPORTED", f"参考图仅支持 png/jpg/jpeg/webp：{raw}")
    if p.stat().st_size > MAX_IMAGE_BYTES:
        raise ApiError(413, "PAYLOAD_TOO_LARGE", f"参考图超过 25MB：{raw}")
    return p.resolve().as_posix() + (suffix or REF_SIZE_SUFFIX)


def _normalize_keyframe(path_raw: str) -> str:
    """Validate a first_frame / last_frame image and return its plain absolute path.

    Unlike Ref2VA `refs`, tela's `first_frame` / `last_frame` fields do NOT accept the ':0.92mp' size suffix
    (passing it makes tela look for a literal file named 'xxx.jpg:0.92mp' and fail with 'last_frame not found').
    """
    raw = path_raw.strip()
    m = _SIZE_SUFFIX_RE.search(raw)
    if m and m.start() > 2:
        raw = raw[:m.start()]
    clean = Path(raw).expanduser().resolve().as_posix()
    # Reuse validation without suffix
    _normalize_ref(clean)
    return clean


def ensure_shot_visual_en(db, shot: Shot) -> str:
    """Return shot's English visual description; if missing and LLM is configured, translate & persist it to director_notes.

    Reference / keyframe image descriptions (vision analysis) are folded in first when available.
    Falls back to offline glossary translation (pure ASCII) so build_request always has an English prompt.
    """
    from app.services.h3_prompt import _leading_sentences, _sentence
    from app.services.image_vision import vision_entries_for_refs
    from app.services.model_registry import english_visual_of

    existing = english_visual_of(shot)
    if existing:
        return existing
    vision_lead = ""
    ventries = vision_entries_for_refs(db, shot)
    if ventries:
        lead_entry = next((e for e in ventries if e["role"] == "first_frame"), None) or ventries[0]
        vision_lead = _leading_sentences(lead_entry.get("description_en") or "", 2).rstrip(".")
    action = (shot.action or "").strip()
    notes = (shot.director_notes or "").strip()
    source = action or notes
    if not source:
        if vision_lead:
            shot.director_notes = _sentence(vision_lead)
            try:
                db.add(shot)
                db.commit()
            except Exception:
                db.rollback()
            return shot.director_notes
        return ""
    # If director_notes already contains pure English lines (e.g. card mix), combine or pick English part
    import re
    en_only = re.sub(r"[一-鿿㐀-䶿，。！？、；：（）《》【】]+", " ", notes).strip()
    from app.services.prompt_translate import translate_to_english
    res = translate_to_english(source if len(source) >= 4 else en_only)
    visual_en = str(res.get("english") or "").strip()
    # Strip any residual CJK characters defensively
    visual_en = re.sub(r"[一-鿿㐀-䶿]+", "", visual_en)
    visual_en = re.sub(r"\s{2,}", " ", visual_en).strip(" ,;")
    if vision_lead:
        if not visual_en:
            visual_en = vision_lead
        elif vision_lead.lower() not in visual_en.lower():
            visual_en = f"{_sentence(vision_lead)} {visual_en}"
    if visual_en and len(visual_en.split()) >= 6:
        # Persist into director_notes only when director_notes is currently Chinese/empty, so we don't clobber manual notes
        if not notes or re.search(r"[一-鿿㐀-䶿]", notes):
            shot.director_notes = visual_en
            try:
                db.add(shot)
                db.commit()
            except Exception:
                db.rollback()
        return visual_en
    return vision_lead


def compile_h3_prompt(shot: Shot, project: Project | None, characters: list[Character], scene: Scene | None, overrides: dict[str, Any], db=None) -> str:
    """Build the official MiniMax-H3 prompt (strictly English).

    Template follows the H3 guide: T2VA / I2VA / FL2VA / L2VA use the three-field structure
    (integrated_multimodal_description + overall_soundscape + non_diegetic_music, with an alignment
    instruction line for image modes); Ref2VA uses the six-section structure.
    When db is provided, vision descriptions of reference / keyframe images enrich characters, scene and prompt.
    """
    explicit = overrides.get("prompt")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()

    from app.services.h3_prompt import build_h3_prompt
    from app.services.model_registry import _english_values, english_shot_context, english_visual_of

    characters_en: list[str] = []
    scene_en = ""
    refs_vision: list[dict] = []
    first_frame_en = ""
    last_frame_en = ""
    shot_refs_roles: list[str] = []
    visual_en = overrides.get("visual_en") if isinstance(overrides.get("visual_en"), str) else ""
    visual_en = (visual_en or "").strip()
    if db is not None:
        ectx = english_shot_context(db, shot)
        characters_en = list(ectx.get("characters_en") or [])
        scene_en = ectx.get("scene_en") or ""
        refs_vision = list(ectx.get("reference_vision") or [])
        first_frame_en = ectx.get("first_frame_en") or ""
        last_frame_en = ectx.get("last_frame_en") or ""
        from app.services.shot_refs import generation_refs
        shot_refs_roles = [r.role for r in generation_refs(db, shot)["all"]]
        if not visual_en:
            visual_en = (ectx.get("visual_en") or ("" if shot_refs_roles else ectx.get("vision_visual_en")) or "").strip()
    else:
        for c in (characters or [])[:4]:
            en = ", ".join(_english_values(c.appearance or {}, c.wardrobe or {}))
            if en:
                characters_en.append(en)
        if scene:
            scene_en = ", ".join(_english_values(scene.environment or {}, scene.lighting or {}))
        if not visual_en:
            visual_en = (english_visual_of(shot) or "").strip()
        refs_vision = [r for r in (overrides.get("_refs_vision") or []) if isinstance(r, dict)]
        shot_refs_roles = list(overrides.get("reference_roles") or [r.get("role") for r in refs_vision if r.get("role")])
        first_frame_en = next((e.get("description_en") or "" for e in refs_vision if e.get("role") == "first_frame"), "")
        last_frame_en = next((e.get("description_en") or "" for e in refs_vision if e.get("role") == "last_frame"), "")

    if overrides.get("use_h3_template") is False:
        parts = [visual_en] if visual_en else ["Cinematic shot, photorealistic, natural lighting, shallow depth of field."]
        conditioned = overrides.get("_mode") != "t2va" and bool(shot_refs_roles or overrides.get("_mode") in ("ref2va", "fl2va"))
        if conditioned:
            parts.append("Preserve the visual identity and setting supplied by the input images.")
        else:
            for en in characters_en[:4]:
                parts.append("Keep character appearance consistent: " + en + ".")
            if scene_en:
                parts.append("Setting: " + scene_en + ".")
        return "\n".join(parts)

    mode = overrides.get("_mode")
    has_first = overrides.get("_has_first")
    has_last = overrides.get("_has_last")
    if has_first is None:
        has_first = "first_frame" in shot_refs_roles
    if has_last is None:
        has_last = "last_frame" in shot_refs_roles
    if mode is None:
        if has_first or has_last:
            mode = "fl2va"
        elif refs_vision or any(r == "reference" for r in shot_refs_roles):
            mode = "ref2va"
        else:
            mode = "t2va"

    frames = overrides.get("_frames")
    try:
        duration_s = int(frames) / 24.0 if frames not in (None, "") else compute_h3_frames(int(getattr(shot, "duration_ms", 5000) or 5000))[0] / 24.0
    except (TypeError, ValueError):
        duration_s = 3.0

    if str(mode or "t2va").strip().lower() == "ref2va":
        # Align <Picture N> labels with the reference images actually sent to Ref2VA (captions may be missing).
        placeholder = {"role": "reference", "summary": "", "subjects": [], "scene": "", "lighting": "", "style": "", "description_en": ""}
        refs_source = overrides.get("_refs_source")
        if db is not None and refs_source != "overrides":
            from app.services.shot_refs import generation_refs
            grouped = generation_refs(db, shot)
            ordered = [r for r in grouped["all"] if r.role == "reference"] or list(grouped["all"])
            if overrides.get("_ref_count"):
                ordered = ordered[: int(overrides["_ref_count"])]
            ordered = ordered[:3]
            if ordered:
                by_id = {e.get("id"): e for e in refs_vision if e.get("id")}
                refs_vision = [dict(by_id.get(r.id) or dict(placeholder, id=r.id), role="reference") for r in ordered]
        else:
            try:
                target_ref_count = min(3, int(overrides.get("_ref_count") or 0))
            except (TypeError, ValueError):
                target_ref_count = 0
            have = sum(1 for e in refs_vision if e.get("role") == "reference")
            if target_ref_count > have:
                refs_vision = list(refs_vision) + [dict(placeholder) for _ in range(target_ref_count - have)]

    return build_h3_prompt(
        visual_en=visual_en, characters_en=characters_en, scene_en=scene_en,
        shot_size=getattr(shot, "shot_size", "medium") or "medium",
        camera_angle=getattr(shot, "camera_angle", "eye_level") or "eye_level",
        camera_motion=getattr(shot, "camera_motion", "static") or "static",
        mode=str(mode or "t2va"), has_first=bool(has_first), has_last=bool(has_last),
        duration_s=duration_s, refs_vision=refs_vision,
        first_frame_en=first_frame_en, last_frame_en=last_frame_en,
    )


def build_request(db: Session, shot: Shot, overrides: dict[str, Any] | None = None) -> dict:
    """Validate shot + overrides and build the POST /v1/videos payload (raises ApiError on invalid input)."""
    overrides = dict(overrides or {})
    project = db.get(Project, shot.project_id)
    # Submission uses the ordered image files directly; no vision analysis is required.
    characters = list(shot.characters or [])
    scene = shot.scene
    refs_raw = _split_refs(overrides.get("refs"))
    raw_mode = str(overrides.get("mode") or "auto").strip().lower()
    if raw_mode in ("i2va", "first_last", "kf2va"):
        raw_mode = "fl2va"
    if raw_mode not in ("auto", "t2va", "fl2va", "ref2va"):
        raise ApiError(422, "VALIDATION_ERROR", "mode 只能是 auto（自动按镜头参考图匹配）、t2va（文生）、fl2va（首尾帧）或 ref2va（参考图生视频）")

    from app.services.shot_refs import generation_refs
    grouped = generation_refs(db, shot)
    first_shot_ref = grouped["first_frame"][0].stored_path if grouped["first_frame"] else ""
    last_shot_ref = grouped["last_frame"][0].stored_path if grouped["last_frame"] else ""
    shot_ref_paths = [r.stored_path for r in grouped["all"]]
    extra_ref_paths = [p for p in shot_ref_paths if p not in (first_shot_ref, last_shot_ref)]

    # Explicit keyframe path overrides > shot reference card roles > ordinary refs
    first_frame_arg = overrides.get("first_frame")
    last_frame_arg = overrides.get("last_frame")
    if first_frame_arg in ("", None) and first_shot_ref and raw_mode != "t2va":
        first_frame_arg = first_shot_ref
    if last_frame_arg in ("", None) and last_shot_ref and raw_mode != "t2va":
        last_frame_arg = last_shot_ref

    if raw_mode == "auto":
        if refs_raw:
            mode = "ref2va"
        elif first_shot_ref or last_shot_ref:
            mode = "fl2va"
        elif extra_ref_paths or shot_ref_paths:
            mode = "ref2va"
        else:
            mode = "t2va"
    else:
        mode = raw_mode

    # Visual prompts are generated explicitly in the storyboard editor.
    if not (overrides.get("prompt") and str(overrides.get("prompt")).strip()):
        from app.services.model_registry import english_visual_of
        if not english_visual_of(shot):
            raise ApiError(422, "SHOT_VISUAL_PROMPT_REQUIRED", "请先在分镜编辑器保存并生成提示词")
    warnings: list[str] = []
    first_frame = ""
    last_frame = ""
    refs: list[str] = []
    refs_source = "overrides" if refs_raw else ""

    if mode == "ref2va":
        if not refs_raw:
            # Ordinary (non-keyframe) refs first, then all if none labelled reference
            pool = extra_ref_paths or shot_ref_paths
            refs_raw = pool
            refs_source = "shot" if pool else ""
        if not refs_raw:
            raise ApiError(422, "TELA_REF_REQUIRED", "参考图生视频（Ref2VA）至少需要一张参考图：请先在「分镜编辑器」给该镜头添加参考图（角色选「参考图」），或手动填写本机图片路径（png/jpg/jpeg/webp）。")
        if len(refs_raw) > 3:
            warnings.append(f"参考图共有 {len(refs_raw)} 张，MiniMax-H3 Ref2VA 一次最多使用前 3 张。")
        refs = [_normalize_ref(r) for r in refs_raw[:3]]
        model = str(overrides.get("model") or REF_MODEL)
        lora = REF_LORA
        if first_shot_ref or last_shot_ref:
            warnings.append("注意：Ref2VA（参考图生视频）只把参考图用于风格/人物/物体参考，不会锁定首帧或尾帧；若希望画面开始/结尾严格落在你的图上，请选「首尾帧模式（FL2VA）」或保持「自动」。")
    else:
        model = str(overrides.get("model") or T2V_MODEL)
        lora = T2V_LORA
        if mode == "fl2va":
            if not first_frame_arg and not last_frame_arg:
                if raw_mode == "fl2va" and not shot_ref_paths and not refs_raw:
                    raise ApiError(422, "TELA_KEYFRAME_REQUIRED", "首尾帧模式（FL2VA）至少需要一张首帧或尾帧图：请在「分镜编辑器 → 镜头参考图」把图片角色设为「首帧」或「尾帧」。")
                # Only ordinary refs existed and user forced fl2va -> promote first ordinary ref as first frame
                fallback = extra_ref_paths or shot_ref_paths
                first_frame_arg = fallback[0]
                warnings.append(f"未标记「首帧/尾帧」角色的图片，已自动把「{Path(fallback[0]).name}」作为首帧使用。")
            if first_frame_arg:
                first_frame = _normalize_keyframe(str(first_frame_arg))
            if last_frame_arg:
                last_frame = _normalize_keyframe(str(last_frame_arg))
            used_shot_keyframe = (first_shot_ref and first_frame_arg == first_shot_ref) or (last_shot_ref and last_frame_arg == last_shot_ref)
            refs_source = "shot" if used_shot_keyframe else "overrides"
            if extra_ref_paths:
                warnings.append(f"首尾帧模式（FL2VA）只用首帧/尾帧两张关键帧，其余 {len(extra_ref_paths)} 张标为「参考图」的图在此模式下不参与生成（如需风格参考请切 Ref2VA）。")
        else:
            if shot_ref_paths:
                warnings.append(f"⚠️ 当前模式是「文生视频（t2va）」，不会使用镜头上的 {len(shot_ref_paths)} 张参考图/尾帧图！如要使用首尾帧或参考图，请把生成模式改为「自动」。")
    size = str(overrides.get("size") or ASPECT_SIZES.get((project.aspect_ratio if project else "16:9") or "16:9", "1312x736"))
    validate_size(size)

    if overrides.get("frames") not in (None, ""):
        frames = validate_frames(overrides["frames"])
        frame_note = ""
    else:
        frames, frame_note = compute_h3_frames(shot.duration_ms or 3000)
    if frame_note:
        warnings.append(frame_note)
    if frames not in (73, 90, 107, 124, 141, 192, 243, 362, 651):
        warnings.append(f"帧数 {frames} 属于合法 17k+5 网格，但本机仅实测过 73 帧；若 mp4 封装失败请改用 73 帧。")

    compile_overrides = dict(overrides)
    compile_overrides["_mode"] = mode
    compile_overrides["_has_first"] = bool(first_frame)
    compile_overrides["_has_last"] = bool(last_frame)
    compile_overrides["_frames"] = frames
    compile_overrides["_ref_count"] = len(refs) if mode == "ref2va" else 0
    compile_overrides["_refs_source"] = refs_source
    prompt = compile_h3_prompt(shot, project, characters, scene, compile_overrides, db=db)

    seed_raw = overrides.get("seed")
    if seed_raw in (None, ""):
        seed = random.randint(1, 2**31 - 1)
    else:
        try:
            seed = int(seed_raw)
        except (TypeError, ValueError) as exc:
            raise ApiError(422, "VALIDATION_ERROR", f"seed 无效：{seed_raw!r}") from exc
        if seed < 1:
            seed = random.randint(1, 2**31 - 1)

    audio = str(overrides.get("audio") or "generate").lower()
    if audio not in ("generate", "none", "forced"):
        raise ApiError(422, "VALIDATION_ERROR", "audio 只能是 generate / none / forced")
    if audio == "forced" and mode == "t2va":
        raise ApiError(422, "VALIDATION_ERROR", "文生视频没有原声可复用，audio 请用 generate 或 none")

    body: dict[str, Any] = {
        "prompt": prompt,
        "size": size,
        "frames": frames,
        "seed": seed,
        "audio": audio,
        "model": model,
        "options": ["lora=none", f"lora={lora}:1.0:branch"],
    }
    if mode == "ref2va":
        body["refs"] = refs
    if mode == "fl2va":
        if first_frame:
            body["first_frame"] = first_frame
        if last_frame:
            body["last_frame"] = last_frame
    return {
        "mode": mode, "model": model, "lora": lora, "size": size, "frames": frames,
        "seed": seed, "audio": audio, "prompt": prompt, "refs": refs,
        "first_frame": first_frame, "last_frame": last_frame, "refs_source": refs_source,
        "body": body, "warnings": warnings,
    }


def preflight(db: Session, shot: Shot, overrides: dict[str, Any] | None = None, base_url: str | None = None) -> dict:
    """Validate everything that can be checked before spending ~2 minutes of GPU time. Never submits."""
    checks: list[dict] = []
    errors: list[str] = []
    req: dict | None = None
    try:
        req = build_request(db, shot, overrides)
        checks.append({"key": "request", "label": "请求参数（提示词 / 尺寸 / 帧数 / 种子）", "ok": True, "detail": f"{req['mode']} · {req['size']} · {req['frames']} 帧 · seed {req['seed']} · audio={req['audio']}"})
        if req["mode"] == "ref2va":
            checks.append({"key": "refs", "label": "参考图文件（Ref2VA 风格/主体参考）", "ok": True, "detail": "、".join(req["refs"])})
        elif req["mode"] == "fl2va":
            parts = []
            if req.get("first_frame"):
                parts.append(f"首帧：{req['first_frame']}")
            if req.get("last_frame"):
                parts.append(f"尾帧：{req['last_frame']}")
            checks.append({"key": "keyframes", "label": "首尾帧关键帧文件（FL2VA 锁定画面首末帧）", "ok": True, "detail": "；".join(parts)})
    except ApiError as exc:
        errors.append(exc.message)
        checks.append({"key": "request", "label": "请求参数（提示词 / 尺寸 / 帧数 / 种子）", "ok": False, "detail": exc.message})

    client = get_client(base_url, timeout_s=4.0)
    try:
        try:
            h = client.health(timeout_s=4.0)
            ready = bool(h.get("ready"))
            checks.append({"key": "service", "label": "tela 服务在线且就绪", "ok": ready, "detail": f"{client.base_url} · ready={ready} · vram_loaded={h.get('vram_loaded')}"})
            if not ready:
                errors.append("tela 服务未就绪")
            if req:
                try:
                    ids = [str(m.get("id")) for m in client.models()]
                    present = req["model"] in ids
                    checks.append({"key": "model", "label": "目标底模已安装", "ok": present, "detail": f"{req['model']}（可用：{', '.join(ids) or '无'}）"})
                    if not present:
                        errors.append(f"tela 未找到底模 {req['model']}")
                except TelaError as exc:
                    checks.append({"key": "model", "label": "目标底模已安装", "ok": False, "detail": redact_secret(exc.message)})
                    errors.append(exc.message)
        except TelaError:
            checks.append({"key": "service", "label": "tela 服务在线且就绪", "ok": False, "detail": "服务未启动（提交时会自动后台启动，或先点「后台启动」）"})
            errors.append("tela 服务未启动")
    finally:
        client.close()

    ok = not errors and all(c["ok"] for c in checks)
    if ok:
        summary = "预检通过：服务在线、底模可用、参数合法，可以提交本地生成（约 110~150 秒）。"
    else:
        summary = "预检未通过：" + "；".join(errors or [c["detail"] for c in checks if not c["ok"]]) + "。"
    return {
        "ok": ok, "summary": summary, "checks": checks,
        "warnings": req["warnings"] if req else [],
        "request_preview": {k: v for k, v in (req["body"] if req else {}).items() if k != "prompt"},
        "compiled_prompt_text": req["prompt"] if req else "",
        "computed_frames": req["frames"] if req else None,
        "mode": req["mode"] if req else None,
    }


# --- jobs --------------------------------------------------------------------


def job_to_dict(j: TelaJob) -> dict:
    from app.services.job_timing import utc_timestamp
    return {
        "id": j.id, "project_id": j.project_id, "shot_id": j.shot_id, "mode": j.mode,
        "remote_video_id": j.remote_video_id, "status": j.status, "progress": j.progress or 0,
        "compiled_prompt_text": j.compiled_prompt_text, "request_payload": j.request_payload or {},
        "result_files": j.result_files or [], "error_message": j.error_message,
        "poll_warning": getattr(j, "_poll_warning", None),
        "output_dir": j.output_dir,
        "created_at": utc_timestamp(j.created_at),
        "started_at": utc_timestamp(j.started_at),
        "finished_at": utc_timestamp(j.finished_at),
    }


def submit_job(db: Session, shot: Shot, overrides: dict[str, Any] | None = None, base_url: str | None = None, auto_start: bool | None = None, output_dir: str | None = None) -> TelaJob:
    p = db.get(Project, shot.project_id)
    if not p or p.id != shot.project_id:
        raise ApiError(400, "CROSS_PROJECT_REFERENCE")
    chosen_out_dir = resolve_output_dir(output_dir)
    req = build_request(db, shot, overrides)
    target = (base_url or settings.tela_base_url or "http://127.0.0.1:8765").strip().rstrip("/")

    client = get_client(target, timeout_s=4.0)
    online = False
    try:
        h = client.health(timeout_s=4.0)
        online = bool(h.get("ready"))
    except Exception:
        online = False
    finally:
        client.close()

    from app.services.gpu_coordinator import prepare_engine_for_job
    prepare_engine_for_job("tela")

    want_auto = settings.tela_auto_start if auto_start is None else auto_start
    if not online and want_auto:
        res = start_background(base_url=target)
        online = bool(res.get("online"))
    if not online:
        raise ApiError(503, "TELA_OFFLINE", f"无法连接到本地 tela 服务（{target}）。请点击「后台启动 tela serve」或检查 TELA_BASE_URL。", details={"base_url": target})

    from app.services.mv_render import compute_shot_fingerprint
    job = TelaJob(
        project_id=shot.project_id, shot_id=shot.id, mode=req["mode"], status="queued",
        compiled_prompt_text=req["prompt"], request_payload=req["body"],
        shot_fingerprint=compute_shot_fingerprint(db, shot.id),
        output_dir=str(chosen_out_dir) if chosen_out_dir else None,
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    client = get_client(target)
    try:
        res = client.create_video(req["body"])
        job.remote_video_id = str(res.get("id") or "")
        job.status = "running" if job.remote_video_id else "failed"
        job.progress = int(res.get("progress") or 0)
        job.started_at = datetime.now(UTC)
        if not job.remote_video_id:
            job.error_message = f"tela 返回了空的视频任务 ID：{str(res)[:200]}"
            job.finished_at = datetime.now(UTC)
    except (TelaError, Exception) as exc:
        job.status = "failed"
        job.error_message = redact_secret(str(exc))[:1000]
        job.finished_at = datetime.now(UTC)
    finally:
        client.close()
    db.commit()
    db.refresh(job)
    return job


def refresh_job_status(db: Session, job: TelaJob, base_url: str | None = None) -> TelaJob:
    if job.status not in ("queued", "running"):
        return job
    if not job.remote_video_id:
        job.status = "failed"
        job.error_message = "缺少 tela 远端任务 ID"
        job.finished_at = datetime.now(UTC)
        db.commit()
        return job
    client = get_client(base_url)
    try:
        return _refresh_job_status_with_client(db, job, client)
    finally:
        client.close()


def _refresh_job_status_with_client(db: Session, job: TelaJob, client: TelaClient) -> TelaJob:
    # Older versions stored polling errors as permanent job errors. Clear those
    # independently of the remote render state, including on recovery.
    job._poll_warning = None
    if (job.error_message or "").startswith("查询 tela 任务进度失败："):
        job.error_message = None
    try:
        st = client.get_video(job.remote_video_id)
    except TelaError as exc:
        if exc.status_code is None or exc.status_code == 429 or exc.status_code >= 500:
            job._poll_warning = "暂未获取最新进度，保留上次进度，稍后自动重试。"
        else:
            job._poll_warning = redact_secret(f"查询进度失败，任务状态尚未确认：{str(exc)[:200]}")
        db.commit()
        return job
    except (ValueError, TypeError) as exc:
        job._poll_warning = redact_secret(f"tela 进度响应格式异常，稍后重试：{str(exc)[:200]}")
        db.commit()
        return job

    remote_status = str(st.get("status") or "")
    try:
        job.progress = max(0, min(100, int(st.get("progress") or 0)))
    except (TypeError, ValueError):
        pass

    if remote_status in ("queued", "pending"):
        job.status = "queued"
        db.commit()
        return job
    if remote_status in ("in_progress", "running"):
        job.status = "running"
        if job.started_at is None:
            job.started_at = datetime.now(UTC)
        db.commit()
        return job
    if remote_status in ("failed", "error", "cancelled", "canceled"):
        err = st.get("error")
        msg = ""
        if isinstance(err, dict):
            msg = f"{err.get('code', '')} {err.get('message', '')}".strip()
        elif err:
            msg = str(err)
        job.status = "cancelled" if remote_status in ("cancelled", "canceled") else "failed"
        job.error_message = redact_secret(msg or f"tela 任务失败：{str(st)[:300]}")[:1000]
        job.finished_at = datetime.now(UTC)
        db.commit()
        return job
    if remote_status == "completed":
        try:
            content = client.download_content(job.remote_video_id)
            out_dir = Path(job.output_dir) if job.output_dir else _out_root() / job.project_id / job.id
            out_dir.mkdir(parents=True, exist_ok=True)
            safe_name = f"tela_{job.id[:8]}_{job.mode}.mp4"
            dest = out_dir / safe_name
            dest.write_bytes(content)
            job.result_files = [{
                "filename": safe_name, "local_path": str(dest.resolve()), "media_type": "video/mp4", "kind": "video",
                "bytes": len(content), "download_url": f"/api/v1/tela/jobs/{job.id}/files/{safe_name}",
            }]
            job.progress = 100
            job.status = "succeeded"
            job.finished_at = datetime.now(UTC)
            job.error_message = None
            db.commit()
            try:
                client.delete_video(job.remote_video_id)  # keep the tela server's temp dir tidy
            except Exception:
                pass
        except TelaError as exc:
            if exc.status_code is None or exc.status_code == 429 or exc.status_code >= 500:
                job._poll_warning = "视频已生成，暂未下载成功，稍后自动重试。"
                db.commit()
                return job
            job.status = "failed"
            job.error_message = redact_secret(f"下载 tela 生成结果失败：{str(exc)[:300]}")[:1000]
            job.finished_at = datetime.now(UTC)
            db.commit()
        except Exception as exc:
            job.status = "failed"
            job.error_message = redact_secret(f"下载 tela 生成结果失败：{str(exc)[:300]}")[:1000]
            job.finished_at = datetime.now(UTC)
            db.commit()
        return job
    # Unknown status: keep polling but surface it
    job.error_message = redact_secret(f"tela 返回未知任务状态：{remote_status!r}")
    db.commit()
    return job


def cancel_job(db: Session, job: TelaJob, base_url: str | None = None) -> TelaJob:
    if job.status not in ("queued", "running"):
        return job
    if job.remote_video_id:
        client = get_client(base_url, timeout_s=5.0)
        try:
            client.delete_video(job.remote_video_id)
        except Exception:
            # tela may refuse to delete an actively rendering job; local tracking still stops.
            pass
        finally:
            client.close()
    job.status = "cancelled"
    job.error_message = "已取消跟踪（tela 不支持中断正在执行的 GPU 渲染；如需立刻释放显存可调用 /free 或停止服务）"
    job.finished_at = datetime.now(UTC)
    db.commit()
    return job


# --- model registry seed -----------------------------------------------------

TELA_EVIDENCE_URL = "https://github.com/sfumato-ai/tela"

TELA_MODEL_SEED = {
    "model": {
        "provider": "minimax_tela", "model_key": "minimax-h3-tela",
        "version_label": "tela 0.5.26 local (INT4 + AnyFlow2 4-step)",
        "support_level": "local_generation", "verification_status": "partial",
        "documentation_url": TELA_EVIDENCE_URL,
        "capabilities": {
            "text_to_video": True, "image_to_video": True, "reference_images": True,
            "native_audio": True, "first_frame": None, "last_frame": None,
        },
        "constraints": {
            "durations_ms": None, "fps": 24, "frame_grid": "17k+5",
            "tested_frames": [73], "min_frames_local": 73, "max_frames": 651,
            "aspect_ratios": ["16:9", "9:16", "1:1"],
            "native_canvas": {"16:9": [1312, 736], "9:16": [736, 1312], "1:1": [1024, 1024]},
            "tested_resolution": "736x1312",
            "checkpoint_text_to_video": T2V_MODEL, "checkpoint_reference": REF_MODEL,
            "lora_text_to_video": T2V_LORA, "lora_reference": REF_LORA,
            "hardware_tested": "RTX 3060 12GB (sm_86), 31.8GB RAM",
        },
    },
    "evidence": [
        ("text_to_video", TELA_EVIDENCE_URL, "tela 0.5.26 MiniMax-H3 FL2VA INT4 + AnyFlow2 4-step LoRA：本机实测 T2VA 736x1312 73 帧带音频成片 105~145 秒（HTTP 1m45s / 1m25s，CLI 124s）"),
        ("reference_images", TELA_EVIDENCE_URL, "tela Ref2VA INT4 + AnyFlow2 Ref2VA LoRA：本机实测参考图生视频 736x1312 73 帧 2m10s，参考图以 refs 传入（:0.92mp 缩放）"),
        ("native_audio", TELA_EVIDENCE_URL, "MiniMax-H3 原生音画同步，tela HTTP 参数 audio=generate 生成 32kHz 立体声 AAC 音轨；audio=none 静音"),
        ("frame_grid_and_min_frames", TELA_EVIDENCE_URL, "H3 帧数 17k+5 @24fps；本机实测 frames=5、22 在 mp4 封装阶段报 ffmpeg broken pipe，73 帧稳定，因此本地限制 >=73 帧"),
        ("host_memory_budget", TELA_EVIDENCE_URL, "本机曾使用 6gb 运行轻量任务，参考图编码也可能触发预算限制。当前默认 auto，并关闭编解码器常驻预加载；可在本地引擎设置中调整预算，重启 tela 后生效。"),
        ("async_http_api", TELA_EVIDENCE_URL, "tela serve 提供 OpenAI 风格异步视频接口：POST /v1/videos -> GET /v1/videos/{id} -> GET /v1/videos/{id}/content；/v1/* 需 Bearer API key"),
    ],
}


def ensure_tela_model_seeds(db: Session) -> None:
    data = TELA_MODEL_SEED["model"]
    mv = db.scalar(select(ModelVersion).where(
        ModelVersion.provider == data["provider"], ModelVersion.model_key == data["model_key"],
        ModelVersion.version_label == data["version_label"],
    ))
    if not mv:
        mv = ModelVersion(**data)
        db.add(mv)
        db.flush()
    for cap, url, note in TELA_MODEL_SEED["evidence"]:
        if not db.scalar(select(ModelCapabilityEvidence).where(
            ModelCapabilityEvidence.model_version_id == mv.id,
            ModelCapabilityEvidence.capability_key == cap,
            ModelCapabilityEvidence.source_url == url,
        )):
            db.add(ModelCapabilityEvidence(
                model_version_id=mv.id, capability_key=cap, source_url=url,
                source_type="official_repo_and_local_benchmark", checked_at=datetime(2026, 12, 30, tzinfo=UTC), notes=note,
            ))
    db.commit()
