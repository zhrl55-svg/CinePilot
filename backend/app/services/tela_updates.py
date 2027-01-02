"""Check official tela releases and perform a user-confirmed, verified Windows update."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

import httpx

from app.api.errors import ApiError
from app.services.local_engine_settings import load_local_engine_settings, save_local_engine_settings
from app.services.tela import find_tela_exe, get_status, managed_status, resolve_models_dir, start_background, stop_background
from app.settings import settings

REPO = "sfumato-ai/tela"
API_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "tela_update_status.json"
_LOCK = threading.RLock()
_ACTIVE_JOB: str | None = None


def _version_from_text(text: str) -> str:
    match = re.search(r"(?<!\d)v?(\d+\.\d+\.\d+(?:[-+][\w.-]+)?)\b", text or "", re.IGNORECASE)
    return match.group(1) if match else ""


def _installation_root(executable: str | Path) -> Path:
    exe = Path(executable).expanduser().resolve(strict=True)
    if not exe.is_file() or exe.name.lower() not in {"tela.exe", "tela"}:
        raise RuntimeError("所选文件不是 tela 可执行文件")
    root = exe.parent.parent if exe.parent.name.lower() == "bin" else exe.parent
    if root == root.parent:
        raise RuntimeError(f"无法确认独立的 tela 安装目录：{root}")
    return root


def _check_installation_writable(root: Path, exe: Path) -> None:
    for directory in dict.fromkeys((root, exe.parent)):
        try:
            fd, name = tempfile.mkstemp(prefix=".cinepilot-write-check-", dir=directory)
            os.close(fd)
            Path(name).unlink()
        except OSError as exc:
            raise RuntimeError(f"tela 安装目录无法写入：{directory}，请检查目录权限") from exc


def installed_tela_version() -> dict:
    managed = managed_status(settings.tela_base_url).get("managed_process")
    command = (managed or {}).get("command") or []
    exe = Path(command[0]) if command else find_tela_exe()
    if not exe:
        return {"installed": False, "version": "", "executable": ""}
    try:
        root = _installation_root(exe)
    except (OSError, RuntimeError) as exc:
        return {"installed": False, "version": "", "executable": str(exe), "error": str(exc)}
    try:
        result = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=10, check=False)
        output = (result.stdout or result.stderr or "").strip()
        return {"installed": result.returncode == 0, "version": _version_from_text(output), "executable": str(exe), "install_dir": str(root), "version_output": output[:200]}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"installed": True, "version": "", "executable": str(exe), "install_dir": str(root), "error": str(exc)[:200]}


def _latest_release() -> dict:
    with httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": "CinePilot-local-updater"}) as client:
        response = client.get(API_URL)
        response.raise_for_status()
        return response.json()


def check_tela_update() -> dict:
    installed = installed_tela_version()
    try:
        release = _latest_release()
    except Exception as exc:
        return {**installed, "check_ok": False, "update_available": False, "error": f"查询 tela 官方版本失败：{str(exc)[:300]}"}
    latest = _version_from_text(str(release.get("tag_name") or ""))
    available = bool(installed.get("version") and latest and _version_key(latest) > _version_key(installed["version"]))
    return {
        **installed, "check_ok": True, "latest_version": latest, "update_available": available,
        "release_url": release.get("html_url", f"https://github.com/{REPO}/releases"),
        "published_at": release.get("published_at"), "release_name": release.get("name") or release.get("tag_name"),
    }


def _version_key(value: str) -> tuple[int, ...]:
    match = re.match(r"^(\d+(?:\.\d+)*)", value)
    return tuple(int(part) for part in match.group(1).split(".")) if match else ()


def _cuda_variant() -> str:
    try:
        result = subprocess.run(["nvidia-smi"], capture_output=True, text=True, timeout=8, check=False)
        match = re.search(r"CUDA Version:\s*(\d+)\.", result.stdout + result.stderr)
        return "cu134" if match and int(match.group(1)) >= 13 else "cu128"
    except (OSError, subprocess.TimeoutExpired):
        return "cu128"


def _release_asset(release: dict, name: str) -> dict:
    asset = next((a for a in release.get("assets", []) if a.get("name") == name), None)
    if not asset:
        raise RuntimeError(f"官方版本中没有 Windows 安装包：{name}")
    return asset


def _download(client: httpx.Client, url: str, path: Path, max_bytes: int = 1_500_000_000, on_progress=None) -> None:
    total = 0
    with client.stream("GET", url) as response:
        response.raise_for_status()
        size = int(response.headers.get("content-length", "0") or 0)
        last_report = 0.0
        with path.open("wb") as out:
            for chunk in response.iter_bytes(1024 * 1024):
                total += len(chunk)
                if total > max_bytes:
                    raise RuntimeError("tela 发布包超过 1.5 GB 安全上限")
                out.write(chunk)
                if on_progress and time.monotonic() - last_report >= 0.5:
                    on_progress(total, size)
                    last_report = time.monotonic()
        if on_progress:
            on_progress(total, size)


def _validate_zip_paths(archive: zipfile.ZipFile) -> None:
    total_unpacked = 0
    for item in archive.infolist():
        path = PurePosixPath(item.filename.replace("\\", "/"))
        if path.is_absolute() or any(part in ("..", "") for part in path.parts):
            raise RuntimeError("官方 ZIP 中出现不安全的路径，已停止更新")
        mode = item.external_attr >> 16
        if stat.S_ISLNK(mode):
            raise RuntimeError("官方 ZIP 中出现符号链接，已停止更新")
        total_unpacked += item.file_size
        if total_unpacked > 2_000_000_000:
            raise RuntimeError("tela 发布包解压体积超过 2 GB 安全上限")


def _read_checksums(path: Path, expected_name: str) -> str:
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == expected_name and re.fullmatch(r"[a-fA-F0-9]{64}", parts[0]):
            return parts[0].lower()
    raise RuntimeError(f"官方 SHA256SUMS 中没有 {expected_name} 的校验值")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_copy(source: Path, target: Path) -> None:
    """Replace on the destination volume, including when TEMP is on another drive."""
    fd, name = tempfile.mkstemp(prefix=".tela-update-", dir=target.parent)
    os.close(fd)
    temporary = Path(name)
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _write_state(job_id: str, **updates) -> dict:
    state = {"id": job_id, "status": "running", "updated_at": datetime.now(UTC).isoformat()}
    if DATA_PATH.is_file():
        try:
            prior = json.loads(DATA_PATH.read_text(encoding="utf-8"))
            if prior.get("id") == job_id:
                state = {**state, **prior}
        except (OSError, ValueError):
            pass
    state.update(updates)
    state["updated_at"] = datetime.now(UTC).isoformat()
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="tela-status-", suffix=".tmp", dir=DATA_PATH.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(state, output, ensure_ascii=False, indent=2)
        os.replace(name, DATA_PATH)
    finally:
        Path(name).unlink(missing_ok=True)
    return state


def read_tela_update_job(job_id: str | None = None) -> dict:
    if not DATA_PATH.is_file():
        return {"status": "idle"}
    try:
        state = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "idle"}
    if job_id and state.get("id") != job_id:
        raise ApiError(404, "TELA_UPDATE_JOB_NOT_FOUND")
    return state


def latest_tela_update_job() -> dict:
    with _LOCK:
        state = read_tela_update_job()
        if state.get("status") in ("queued", "running") and state.get("id") != _ACTIVE_JOB:
            return _write_state(state["id"], status="failed", message="更新因后端重启而中断，请检查安装状态后重试")
        return state


def queue_tela_update() -> dict:
    global _ACTIVE_JOB
    with _LOCK:
        if _ACTIVE_JOB:
            current = read_tela_update_job(_ACTIVE_JOB)
            if current.get("status") in ("queued", "running"):
                raise ApiError(409, "TELA_UPDATE_IN_PROGRESS", "tela 更新正在进行")
        job_id = str(uuid.uuid4())
        _ACTIVE_JOB = job_id
        state = _write_state(job_id, status="queued", message="正在排队准备更新 tela")
        return state


def run_tela_update(job_id: str) -> None:
    global _ACTIVE_JOB
    backup_root: Path | None = None
    temp_root: Path | None = None
    replaced: list[tuple[Path, Path | None]] = []
    managed_was_running = False
    service_stopped = False
    settings_saved = False
    original_settings = None
    keep_backup = False
    _write_state(job_id, status="running", progress=5, message="正在检查官方发布和本机安装状态")
    try:
        installed = installed_tela_version()
        if not installed.get("installed") or not installed.get("executable"):
            raise RuntimeError("没有找到可用的 tela.exe；请先在本地引擎设置中选择正确的安装目录")
        old_exe = Path(installed["executable"]).resolve(strict=True)
        install_root = _installation_root(old_exe)
        _check_installation_writable(install_root, old_exe)
        _write_state(job_id, progress=8, message=f"已确认原安装目录：{install_root}", install_dir=str(install_root), executable=str(old_exe))
        release = _latest_release()
        latest = _version_from_text(str(release.get("tag_name") or ""))
        if not latest or _version_key(latest) <= _version_key(installed.get("version", "")):
            raise RuntimeError(f"当前 tela {installed.get('version') or '未知版本'} 已是最新版本，无需更新")

        original_settings = load_local_engine_settings()
        models_dir = resolve_models_dir().resolve()
        if not models_dir.is_dir():
            raise RuntimeError(f"模型目录不存在：{models_dir}。请先在本地引擎设置中指定实际模型目录")
        variant = _cuda_variant()
        archive_name = f"tela-windows-x86_64-{variant}.zip"
        package = _release_asset(release, archive_name)
        checksums = _release_asset(release, "SHA256SUMS.txt")
        _write_state(job_id, progress=15, message=f"已选中官方 {variant} 包，正在下载和校验", latest_version=latest, current_version=installed.get("version"))

        temp_root = Path(tempfile.mkdtemp(prefix="cinepilot-tela-update-"))
        archive_path = temp_root / archive_name
        checksum_path = temp_root / "SHA256SUMS.txt"
        with httpx.Client(timeout=httpx.Timeout(60, read=300), follow_redirects=True, headers={"User-Agent": "CinePilot-local-updater"}) as client:
            _download(client, checksums["browser_download_url"], checksum_path, max_bytes=2_000_000)
            def report_download(done: int, size: int) -> None:
                progress = 15 + int(40 * min(done / size, 1)) if size else 15
                _write_state(job_id, progress=progress, downloaded_bytes=done, total_bytes=size,
                             message=f"正在下载官方程序包 {done / 1048576:.1f} / {size / 1048576:.1f} MB" if size else f"正在下载官方程序包 {done / 1048576:.1f} MB")
            _download(client, package["browser_download_url"], archive_path, on_progress=report_download)
        _write_state(job_id, progress=58, message="正在校验下载包 SHA-256")
        expected = _read_checksums(checksum_path, archive_name)
        actual = _sha256_file(archive_path)
        if actual != expected:
            raise RuntimeError("下载包 SHA-256 与官方校验值不一致，已取消更新")

        stage = temp_root / "staged"
        stage.mkdir()
        with zipfile.ZipFile(archive_path) as archive:
            _validate_zip_paths(archive)
            archive.extractall(stage)
        staged_exe = stage / "bin" / "tela.exe"
        if not staged_exe.is_file():
            raise RuntimeError("官方 ZIP 解压后未找到 bin/tela.exe")
        check = subprocess.run([str(staged_exe), "--version"], capture_output=True, text=True, timeout=15, check=False)
        staged_version = _version_from_text(check.stdout or check.stderr or "")
        if check.returncode != 0 or staged_version != latest:
            raise RuntimeError(f"下载包版本检查失败（预期 {latest}，实际 {staged_version or '未知'}）")

        service_state = managed_status(settings.tela_base_url)
        managed_was_running = bool(service_state.get("managed_running"))
        if managed_was_running:
            stop_background(base_url=settings.tela_base_url)
            service_stopped = True
            deadline = time.time() + 30
            while time.time() < deadline and get_status(settings.tela_base_url).get("online"):
                time.sleep(0.5)
            if get_status(settings.tela_base_url).get("online"):
                raise RuntimeError("CinePilot 托管的 tela 服务未能在 30 秒内停止，已取消更新")
        elif get_status(settings.tela_base_url).get("online"):
            raise RuntimeError("tela 服务由外部进程启动，请先停止外部服务再更新")

        _write_state(job_id, progress=70, message="版本与官方 SHA-256 校验通过，正在替换程序文件", latest_version=latest, current_version=installed.get("version"))
        backup_root = temp_root / "backup"
        for source in (p for p in stage.rglob("*") if p.is_file()):
            relative = source.relative_to(stage)
            if relative.parts[0].lower() in {"models", "cache", "data", "output", "logs"}:
                continue
            if old_exe.parent == install_root and relative.parts[0].lower() == "bin":
                relative = Path(*relative.parts[1:])
            target = (install_root / relative).resolve()
            if not target.is_relative_to(install_root):
                raise RuntimeError(f"目标文件超出原安装目录：{relative}")
            target.parent.mkdir(parents=True, exist_ok=True)
            backup = None
            if target.exists():
                backup = backup_root / relative
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, backup)
            _atomic_copy(source, target)
            replaced.append((target, backup))

        new_exe = old_exe
        post = subprocess.run([str(new_exe), "--version"], capture_output=True, text=True, timeout=15, check=False)
        verified = _version_from_text(post.stdout or post.stderr or "")
        if post.returncode != 0 or verified != latest:
            raise RuntimeError(f"安装后版本检查失败（预期 {latest}，实际 {verified or '未知'}）")
        save_local_engine_settings({"tela_install_dir": str(install_root), "tela_exe_path": str(new_exe), "tela_models_dir": str(models_dir)})
        settings_saved = True
        if managed_was_running:
            restarted = start_background(base_url=settings.tela_base_url, timeout_s=settings.tela_start_timeout_s)
            if not restarted.get("online"):
                stop_background(base_url=settings.tela_base_url)
                raise RuntimeError("更新后 tela 服务未能就绪，正在回滚")
        _write_state(job_id, status="succeeded", progress=100, message=f"tela 已更新到 {latest}", current_version=latest, latest_version=latest, finished_at=datetime.now(UTC).isoformat())
    except Exception as exc:
        for target, backup in reversed(replaced):
            try:
                if backup and backup.is_file():
                    _atomic_copy(backup, target)
                elif target.is_file():
                    target.unlink()
            except OSError:
                keep_backup = True
        if settings_saved and original_settings is not None:
            try:
                save_local_engine_settings(original_settings)
            except (OSError, ValueError):
                pass
        if service_stopped:
            try:
                start_background(base_url=settings.tela_base_url, timeout_s=settings.tela_start_timeout_s)
            except Exception:
                pass
        recovery = f"；部分文件回滚失败，备份保留在 {backup_root}" if keep_backup else ""
        _write_state(job_id, status="failed", message=f"tela 更新失败：{str(exc)[:600]}{recovery}", finished_at=datetime.now(UTC).isoformat())
    finally:
        if temp_root and temp_root.is_dir() and not keep_backup:
            shutil.rmtree(temp_root, ignore_errors=True)
        with _LOCK:
            if _ACTIVE_JOB == job_id:
                _ACTIVE_JOB = None
