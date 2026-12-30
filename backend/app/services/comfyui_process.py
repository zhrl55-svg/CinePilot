"""Headless background ComfyUI process manager (F012).

- Auto-detects local ComfyUI installations (ComfyUI Desktop standalone installs, custom installs).
- Launches ComfyUI main.py in headless background mode (hidden console window on Windows, no browser auto-open).
- Never kills externally started ComfyUI processes: only PIDs tracked as spawned by this CinePilot instance can be stopped.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.api.errors import ApiError
from app.settings import settings

_LOCK = threading.Lock()

# Registry of processes spawned by this CinePilot backend process.
# {pid: {"pid", "base_url", "command", "started_at", "log_path", "install_dir", "process"}}
_MANAGED: dict[int, dict] = {}
_LOG_HANDLES: dict[int, object] = {}


def _appdata_dir() -> Path:
    return Path(os.environ.get("APPDATA") or str(Path.home() / "AppData/Roaming"))


def _read_desktop_settings() -> dict:
    p = _appdata_dir() / "Comfy Desktop" / "settings.json"
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _candidate_roots() -> list[Path]:
    roots: list[Path] = []
    if settings.comfyui_install_dir:
        roots.append(Path(settings.comfyui_install_dir).expanduser())
    ds = _read_desktop_settings()
    if ds.get("installDir"):
        idir = Path(str(ds["installDir"]))
        if idir.is_dir():
            for child in sorted(idir.iterdir(), reverse=True):
                if child.is_dir() and (child / "ComfyUI" / "main.py").is_file():
                    roots.append(child / "ComfyUI")
    for base in (
        Path("D:/Comfy-Desktop/ComfyUI-Installs"),
        Path("C:/Comfy-Desktop/ComfyUI-Installs"),
        Path.home() / "ComfyUI",
        Path.home() / "Documents/ComfyUI",
        Path("D:/ComfyUI"),
        Path("D:/ComfyUI_windows_portable/ComfyUI"),
    ):
        if base.is_dir():
            if (base / "main.py").is_file():
                roots.append(base)
            for child in sorted(base.iterdir(), reverse=True):
                if child.is_dir() and (child / "ComfyUI" / "main.py").is_file():
                    roots.append(child / "ComfyUI")
                elif child.is_dir() and child.name == "ComfyUI" and (child / "main.py").is_file():
                    roots.append(child)
    # Deduplicate preserving order, prefer paths that have custom_nodes or .venv
    seen: set[str] = set()
    out: list[Path] = []
    for r in roots:
        key = str(r.resolve()).lower()
        if key not in seen and (r / "main.py").is_file():
            seen.add(key)
            out.append(r.resolve())
    return out


def _pick_python(root: Path) -> Path | None:
    candidates = [
        root / ".venv/Scripts/python.exe",
        root.parent / ".venv/Scripts/python.exe",
        root.parent / "standalone-env/python.exe",
        root.parent / "python_embeded/python.exe",
        root / ".venv/bin/python",
        root.parent / "python_embeded/python.exe",
    ]
    if settings.comfyui_python_path:
        p = Path(settings.comfyui_python_path).expanduser()
        return p if p.is_file() else None
    for c in candidates:
        if c.is_file():
            return c.resolve()
    return None


def detect_installations() -> list[dict]:
    """List locally detected ComfyUI installs (newest / most complete first)."""
    ds = _read_desktop_settings()
    out: list[dict] = []
    for root in _candidate_roots():
        py = _pick_python(root)
        cn_dir = root / "custom_nodes"
        cn_count = sum(1 for _ in cn_dir.iterdir()) if cn_dir.is_dir() else 0
        out.append({
            "install_dir": str(root),
            "main_py": str(root / "main.py"),
            "python_exe": str(py) if py else "",
            "python_found": py is not None,
            "custom_nodes_count": cn_count,
            "has_user_dir": (root / "user").is_dir(),
            "input_dir_hint": ds.get("inputDir") or str(root / "input"),
            "output_dir_hint": ds.get("outputDir") or str(root / "output"),
        })
    out.sort(key=lambda x: (x["python_found"], x["custom_nodes_count"]), reverse=True)
    return out


def _discover_extra_model_yamls(root: Path) -> list[str]:
    if settings.comfyui_extra_model_paths:
        return [s.strip() for s in settings.comfyui_extra_model_paths.split(",") if s.strip() and Path(s.strip()).is_file()]
    yamls: list[str] = []
    mp_dir = _appdata_dir() / "Comfy Desktop" / "instance-model-paths"
    # Prefer yaml matching the root's parent installation id in installations.json if possible
    inst_file = _appdata_dir() / "Comfy Desktop" / "installations.json"
    preferred_id = None
    if inst_file.is_file():
        try:
            for item in json.loads(inst_file.read_text(encoding="utf-8")):
                ip = item.get("installPath")
                if ip and Path(ip).resolve() in (root.resolve(), root.resolve().parent):
                    preferred_id = item.get("id")
                    break
        except Exception:
            pass
    candidates: list[Path] = []
    if preferred_id and mp_dir.is_dir():
        p = mp_dir / f"{preferred_id}.yaml"
        if p.is_file():
            candidates.append(p)
    if mp_dir.is_dir():
        candidates.extend(sorted(mp_dir.glob("*.yaml")))
    candidates.append(root / "extra_model_paths.yaml")
    candidates.append(root / "user/default/comfy.extra_model_paths.yaml")
    for c in candidates:
        if c.is_file() and str(c.resolve()) not in yamls:
            yamls.append(str(c.resolve()))
            # Prefer a single Desktop YAML (they all point to the same shared dir); avoid duplicating identical configs
            break
    return yamls


def build_launch_plan(install_dir: str | None = None, base_url: str | None = None, extra_args: list[str] | None = None) -> dict:
    installs = detect_installations()
    chosen = None
    if install_dir:
        root = Path(install_dir).expanduser().resolve()
        for it in installs:
            if Path(it["install_dir"]).resolve() == root:
                chosen = it
                break
        if not chosen and (root / "main.py").is_file():
            py = _pick_python(root)
            chosen = {"install_dir": str(root), "main_py": str(root / "main.py"), "python_exe": str(py) if py else "", "python_found": py is not None}
        if not chosen:
            raise ApiError(422, "COMFYUI_INSTALL_NOT_FOUND", f"指定目录下未找到 ComfyUI main.py：{install_dir}")
    else:
        chosen = next((i for i in installs if i["python_found"]), None)
        if not chosen:
            raise ApiError(404, "COMFYUI_INSTALL_NOT_FOUND", "未在本机自动识别到 ComfyUI 安装目录（main.py 与自带 Python 环境）。可在环境变量 COMFYUI_INSTALL_DIR 指定。")

    root = Path(chosen["install_dir"])
    py = chosen["python_exe"]
    if not chosen["python_found"]:
        raise ApiError(422, "COMFYUI_PYTHON_NOT_FOUND", f"未找到 {root} 对应的 Python 解释器（.venv/standalone-env），请通过 COMFYUI_PYTHON_PATH 指定")

    url = (base_url or settings.comfyui_base_url or "http://127.0.0.1:8188").strip().rstrip("/")
    parsed = urlparse(url if "://" in url else f"http://{url}")
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8188

    ds = _read_desktop_settings()
    user_dir = root / "user"
    cmd = [py, str(root / "main.py"), "--listen", host, "--port", str(port), "--disable-auto-launch"]
    if user_dir.is_dir():
        cmd += ["--user-directory", str(user_dir)]

    yamls = _discover_extra_model_yamls(root)
    for y in yamls:
        cmd += ["--extra-model-paths-config", y]

    in_dir = settings.comfyui_input_dir or ds.get("inputDir")
    if in_dir and Path(str(in_dir)).is_dir():
        cmd += ["--input-directory", str(in_dir)]
    out_dir = settings.comfyui_output_dir_native or ds.get("outputDir")
    if out_dir and Path(str(out_dir)).parent.is_dir():
        Path(str(out_dir)).mkdir(parents=True, exist_ok=True)
        cmd += ["--output-directory", str(out_dir)]

    extra = list(extra_args or [])
    if settings.comfyui_launch_extra_args:
        import shlex
        extra.extend(shlex.split(settings.comfyui_launch_extra_args, posix=False))
    cmd.extend(extra)

    return {
        "install_dir": str(root),
        "python_exe": py,
        "base_url": f"http://{host}:{port}" if parsed.scheme != "https" else url,
        "host": host,
        "port": port,
        "command": cmd,
        "extra_model_yamls": yamls,
        "input_dir": in_dir if in_dir and Path(str(in_dir)).is_dir() else str(root / "input"),
        "output_dir": str(out_dir) if out_dir else str(root / "output"),
        "cwd": str(root),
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
    """Return status of CinePilot-spawned background ComfyUI processes."""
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
                continue
            alive_items.append({k: v for k, v in meta.items() if k != "process"})
    target_url = (base_url or "").rstrip("/")
    matched = None
    if target_url:
        matched = next((m for m in alive_items if m["base_url"].rstrip("/") == target_url), None)
    elif alive_items:
        matched = alive_items[0]
    return {
        "managed_running": matched is not None,
        "managed_process": matched,
        "managed_processes": alive_items,
        "source": ("cinepilot_managed" if matched else None),
    }


def _log_file_for(port: int) -> tuple[Path, object]:
    log_dir = Path(settings.comfyui_output_dir or "data/comfyui_outputs").resolve().parent / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    p = (log_dir / f"comfyui-headless-{port}-{ts}.log").resolve()
    return p, open(p, "a", encoding="utf-8", buffering=1)


def tail_log(log_path: str, max_lines: int = 30) -> list[str]:
    p = Path(log_path)
    if not p.is_file():
        return []
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        return lines[-max_lines:]
    except Exception:
        return []


def start_background(base_url: str | None = None, install_dir: str | None = None, extra_args: list[str] | None = None, timeout_s: float | None = None) -> dict:
    """Spawn headless ComfyUI and block-poll /system_stats until online or timeout."""
    target = (base_url or settings.comfyui_base_url or "http://127.0.0.1:8188").rstrip("/")
    # If an external ComfyUI is already online at target URL, do not launch a duplicate.
    try:
        r = httpx.get(f"{target}/system_stats", timeout=3.0)
        if r.status_code == 200:
            return {
                "started": False, "already_running": True, "managed": False, "source": "external",
                "base_url": target, "online": True,
                "message": f"{target} 已有外部运行的 ComfyUI 在运行，直接复用（不会将其登记为 CinePilot 托管进程）。",
            }
    except Exception:
        pass

    with _LOCK:
        # Check whether we already spawned a live process for this target URL
        for pid, meta in list(_MANAGED.items()):
            if meta["base_url"] == target and meta["process"].poll() is None:
                already_pid = pid
                break
        else:
            already_pid = None
    if already_pid is not None:
        return _wait_until_online(already_pid, target)

    plan = build_launch_plan(install_dir=install_dir, base_url=target, extra_args=extra_args)
    log_path, fh = _log_file_for(plan["port"])
    fh.write(f"=== CinePilot headless launch at {datetime.now(UTC).isoformat()} ===\n")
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
            plan["command"], cwd=plan["cwd"], stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT,
            creationflags=creationflags, startupinfo=startupinfo, close_fds=True,
        )
    except Exception as exc:
        fh.close()
        raise ApiError(500, "COMFYUI_LAUNCH_FAILED", f"后台启动 ComfyUI 失败：{exc}") from exc

    with _LOCK:
        _MANAGED[proc.pid] = {
            "pid": proc.pid, "base_url": plan["base_url"], "command": plan["command"],
            "started_at": datetime.now(UTC).isoformat(), "log_path": str(log_path),
            "install_dir": plan["install_dir"], "process": proc,
        }
        _LOG_HANDLES[proc.pid] = fh

    res = _wait_until_online(proc.pid, plan["base_url"], timeout_s=timeout_s)
    return res


def _wait_until_online(pid: int, base_url: str, timeout_s: float | None = None) -> dict:
    deadline = time.monotonic() + (timeout_s or settings.comfyui_start_timeout_s or 180.0)
    with _LOCK:
        meta = _MANAGED.get(pid, {})
        log_path = meta.get("log_path", "")
    while time.monotonic() < deadline:
        with _LOCK:
            proc: subprocess.Popen | None = _MANAGED.get(pid, {}).get("process")
        if proc is not None and proc.poll() is not None:
            return {
                "started": False, "online": False, "managed": False, "pid": pid, "log_path": log_path,
                "log_tail": tail_log(log_path, 40),
                "message": f"ComfyUI 后台进程已提前退出（退出码 {proc.returncode}）。请查看下方启动日志定位原因。",
            }
        try:
            r = httpx.get(f"{base_url}/system_stats", timeout=2.0)
            if r.status_code == 200:
                return {
                    "started": True, "already_running": False, "online": True, "managed": True, "source": "cinepilot_managed",
                    "pid": pid, "base_url": base_url, "log_path": log_path, "log_tail": tail_log(log_path, 15),
                    "message": f"CinePilot 已在后台无界面启动 ComfyUI（PID {pid}，{base_url}）。",
                }
        except Exception:
            pass
        time.sleep(2.0)

    return {
        "started": True, "online": False, "managed": True, "pid": pid, "base_url": base_url, "log_path": log_path,
        "log_tail": tail_log(log_path, 40),
        "message": f"已后台拉起进程（PID {pid}），但在 {int(timeout_s or settings.comfyui_start_timeout_s)} 秒内尚未就绪。ComfyUI 首次加载节点较多可能较慢，可稍后点击「刷新状态」。",
    }


def stop_background(base_url: str | None = None, pid: int | None = None, timeout_s: float = 25.0) -> dict:
    """Stop ONLY ComfyUI processes that were spawned by this CinePilot instance."""
    target = (base_url or settings.comfyui_base_url or "http://127.0.0.1:8188").rstrip("/")
    to_stop: list[int] = []
    with _LOCK:
        for p_id, meta in _MANAGED.items():
            if pid is not None and p_id != pid:
                continue
            if pid is None and meta["base_url"] != target:
                continue
            proc: subprocess.Popen | None = meta.get("process")
            if proc is not None and proc.poll() is None:
                to_stop.append(p_id)
            elif pid is not None:
                raise ApiError(409, "COMFYUI_NOT_MANAGED", f"进程 {pid} 不是由当前 CinePilot 拉起的后台 ComfyUI 进程（可能已退出或为外部自行启动），拒绝停止。")
        if pid is not None and not to_stop:
            raise ApiError(409, "COMFYUI_NOT_MANAGED", f"进程 {pid} 不在 CinePilot 托管列表中，绝不停止外部进程。")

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
            raise ApiError(500, "COMFYUI_STOP_FAILED", f"停止后台 ComfyUI (PID {p_id}) 失败：{exc}") from exc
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
        "message": f"已停止由 CinePilot 拉起的后台 ComfyUI 进程：{stopped}" if stopped else "当前没有可停止的 CinePilot 托管后台 ComfyUI 进程（外部启动的进程不会被关闭）。",
    }


def logs_for_managed(base_url: str | None = None) -> dict:
    ms = managed_status(base_url)
    mp = ms.get("managed_process")
    if not mp:
        return {"managed_running": False, "lines": []}
    return {"managed_running": True, "pid": mp["pid"], "log_path": mp["log_path"], "lines": tail_log(mp["log_path"], 80)}
