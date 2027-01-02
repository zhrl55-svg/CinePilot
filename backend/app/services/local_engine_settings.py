"""Persist and inspect user-selected local engine folders."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from app.settings import settings

CONFIG_PATH = Path(__file__).resolve().parents[2] / "data" / "local_engines.json"
PERSISTED_KEYS = (
    "comfyui_install_dir", "comfyui_workflows_dir", "comfyui_image_workflow_path", "comfyui_base_url", "comfyui_extra_model_paths",
    "tela_install_dir", "tela_exe_path", "tela_models_dir", "tela_base_url", "tela_ram_budget",
)


def load_local_engine_settings() -> dict:
    if CONFIG_PATH.is_file():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            for key in PERSISTED_KEYS:
                if isinstance(data.get(key), str):
                    setattr(settings, key, data[key])
        except (OSError, ValueError, TypeError):
            pass
    return {key: getattr(settings, key) for key in PERSISTED_KEYS}


def save_local_engine_settings(data: dict) -> dict:
    current = load_local_engine_settings()
    for key in PERSISTED_KEYS:
        value = data.get(key, current[key])
        if not isinstance(value, str):
            raise ValueError(f"{key} 必须是字符串")
        value = value.strip()
        setattr(settings, key, value)
        current[key] = value
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix="local_engines_", suffix=".tmp", dir=str(CONFIG_PATH.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(current, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, CONFIG_PATH)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return current


def resolve_comfyui_root(path: str) -> Path | None:
    selected = Path(path).expanduser()
    candidates = [selected, selected / "ComfyUI"]
    if selected.is_dir():
        try:
            candidates.extend(child / "ComfyUI" for child in selected.iterdir() if child.is_dir())
            candidates.extend(child for child in selected.iterdir() if child.is_dir())
        except OSError:
            pass
    for candidate in candidates:
        if (candidate / "main.py").is_file():
            return candidate.resolve()
    return None


def scan_workflows(paths: list[Path]) -> list[dict]:
    rows = []
    seen: set[str] = set()
    for folder in paths:
        if not folder.is_dir():
            continue
        try:
            files = list(folder.rglob("*.json"))[:500]
        except OSError:
            continue
        for file in files:
            key = str(file.resolve()).lower()
            if key in seen:
                continue
            seen.add(key)
            try:
                raw = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            nodes = raw.get("nodes", []) if isinstance(raw, dict) else []
            has_subgraphs = False
            if isinstance(raw, dict):
                has_subgraphs = bool((raw.get("definitions") or {}).get("subgraphs"))
            if isinstance(raw, dict) and not nodes:
                nodes = list(raw.values())
            types = []
            for node in nodes:
                if isinstance(node, dict):
                    node_type = str(node.get("type") or node.get("class_type") or "")
                    if node_type:
                        types.append(node_type)
            image_output = any(t in {"SaveImage", "PreviewImage", "SaveImageAdvanced"} for t in types)
            video_output = any("SaveVideo" in t or "VideoCombine" in t for t in types)
            prompt_input = any(t in {"CLIPTextEncode", "CLIPTextEncodeFlux", "TextEncodeQwenImageEditPlus", "TextEncodeLumina2"} for t in types)
            rows.append({
                "name": file.stem, "path": str(file.resolve()), "size_kb": round(file.stat().st_size / 1024, 1),
                "image_output": image_output, "video_output": video_output,
                "prompt_input_detected": prompt_input,
                # ComfyUI's nested-subgraph canvas format needs flattening before it can be
                # submitted as an API graph. Keep it visible, but don't offer it as runnable.
                "candidate_for_image_generation": image_output and prompt_input and not has_subgraphs,
                "requires_subgraph_flattening": has_subgraphs,
                "node_types": sorted(set(types))[:40],
            })
    return rows


def scan_comfyui() -> dict:
    configured = settings.comfyui_install_dir.strip()
    root = resolve_comfyui_root(configured) if configured else None
    if root is None:
        from app.services.comfyui_process import detect_installations
        detected = detect_installations()
        if detected:
            root = Path(detected[0]["install_dir"])
    if root is None:
        return {"found": False, "message": "没有检测到 ComfyUI 安装目录，请选择包含 main.py 的目录。", "models": [], "workflows": []}

    model_rows = []
    model_dirs = [(category, root / "models" / category) for category in ("diffusion_models", "checkpoints", "text_encoders", "vae", "loras", "unet")]
    for config in [p.strip() for p in settings.comfyui_extra_model_paths.split(",") if p.strip()]:
        yaml_path = Path(config).expanduser()
        if not yaml_path.is_file():
            continue
        try:
            text = yaml_path.read_text(encoding="utf-8", errors="ignore")
            base_match = re.search(r"^\s*base_path\s*:\s*['\"]?([^\r\n#'\"]+)", text, re.MULTILINE)
            base = Path(base_match.group(1).strip()).expanduser() if base_match else yaml_path.parent
            categories = {"diffusion_models", "checkpoints", "text_encoders", "vae", "loras", "unet"}
            current_category = ""
            for line in text.splitlines():
                match = re.match(r"^\s{2,}([\w-]+)\s*:\s*(.*?)\s*$", line)
                if match and match.group(1) in categories:
                    current_category = match.group(1)
                    raw_path = match.group(2).strip().strip("'\"")
                    if raw_path:
                        candidate = Path(raw_path)
                        model_dirs.append((match.group(1), candidate if candidate.is_absolute() else base / candidate))
                elif current_category and line[:1].isspace() and line.strip() and not line.strip().startswith("#"):
                    raw_path = line.strip().lstrip("- ").strip("'\"\t")
                    if raw_path:
                        candidate = Path(raw_path)
                        model_dirs.append((current_category, candidate if candidate.is_absolute() else base / candidate))
                elif line and not line[:1].isspace():
                    current_category = ""
        except OSError:
            pass
    model_seen = set()
    for category, folder in model_dirs:
        if not folder.is_dir():
            continue
        try:
            for file in folder.rglob("*"):
                if file.is_file() and file.suffix.lower() in (".safetensors", ".ckpt", ".gguf"):
                    resolved = str(file.resolve())
                    if resolved.lower() in model_seen:
                        continue
                    model_seen.add(resolved.lower())
                    model_rows.append({"name": file.name, "category": category, "path": resolved, "size_gb": round(file.stat().st_size / 1e9, 2)})
        except OSError:
            pass
    workflow_dirs = [root / "user" / "default" / "workflows", root / "workflows"]
    if settings.comfyui_workflows_dir:
        workflow_dirs.insert(0, Path(settings.comfyui_workflows_dir).expanduser())
    workflows = scan_workflows(workflow_dirs)
    return {
        "found": True, "install_dir": str(root), "base_url": settings.comfyui_base_url,
        "models": model_rows[:500], "workflows": workflows,
        "image_workflow_count": sum(1 for w in workflows if w["candidate_for_image_generation"]),
    }


def scan_tela() -> dict:
    from app.services.tela import find_tela_exe, resolve_models_dir

    selected = Path(settings.tela_install_dir).expanduser() if settings.tela_install_dir else None
    exe = Path(settings.tela_exe_path).expanduser() if settings.tela_exe_path else find_tela_exe()
    if selected and selected.is_dir():
        for candidate in (selected / "tela.exe", selected / "bin" / "tela.exe", selected / "bin" / "tela"):
            if candidate.is_file():
                exe = candidate
                break
    model_root = resolve_models_dir()
    models = []
    if model_root and model_root.is_dir():
        try:
            for file in model_root.rglob("*"):
                if file.is_file() and file.suffix.lower() in (".safetensors", ".gguf", ".bin", ".pt"):
                    models.append({"name": file.name, "path": str(file.resolve()), "size_gb": round(file.stat().st_size / 1e9, 2)})
                    if len(models) >= 500:
                        break
        except OSError:
            pass
    return {
        "install_dir": str(selected.resolve()) if selected and selected.is_dir() else settings.tela_install_dir,
        "executable": str(exe.resolve()) if exe and exe.is_file() else "",
        "executable_found": bool(exe and exe.is_file()),
        "models_dir": str(model_root.resolve()) if model_root and model_root.is_dir() else str(model_root or ""),
        "models_dir_found": bool(model_root and model_root.is_dir()), "models": models,
        "base_url": settings.tela_base_url,
    }
