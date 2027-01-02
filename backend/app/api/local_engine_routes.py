from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.api.errors import ApiError
from app.services.local_engine_settings import load_local_engine_settings, save_local_engine_settings, scan_comfyui, scan_tela

router = APIRouter(prefix="/api/v1")


class LocalEngineSettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    comfyui_install_dir: str = Field(default="", max_length=800)
    comfyui_workflows_dir: str = Field(default="", max_length=800)
    comfyui_image_workflow_path: str = Field(default="", max_length=800)
    comfyui_base_url: str = Field(default="http://127.0.0.1:8188", max_length=300)
    comfyui_extra_model_paths: str = Field(default="", max_length=2000)
    tela_install_dir: str = Field(default="", max_length=800)
    tela_exe_path: str = Field(default="", max_length=800)
    tela_models_dir: str = Field(default="", max_length=800)
    tela_base_url: str = Field(default="http://127.0.0.1:8765", max_length=300)
    tela_ram_budget: str = Field(default="auto", pattern=r"^(auto|[1-9][0-9]*(\.[0-9]+)?(gb|gib|mb|mib))$", max_length=24)


@router.get("/settings/local-engines")
def read_local_engine_settings():
    return {"settings": load_local_engine_settings()}


@router.put("/settings/local-engines")
def update_local_engine_settings(payload: LocalEngineSettingsBody):
    try:
        settings = save_local_engine_settings(payload.model_dump())
    except (OSError, ValueError) as exc:
        raise ApiError(500, "LOCAL_ENGINE_SETTINGS_SAVE_FAILED", str(exc)[:300]) from exc
    return {"settings": settings, "message": "本地引擎目录已保存"}


@router.post("/settings/local-engines/scan")
def scan_local_engines():
    try:
        return {"comfyui": scan_comfyui(), "tela": scan_tela()}
    except OSError as exc:
        raise ApiError(422, "LOCAL_ENGINE_SCAN_FAILED", str(exc)[:300]) from exc


@router.post("/settings/local-engines/pick-directory")
def pick_local_engine_directory(engine: Literal["comfyui", "comfyui_workflows", "tela"]):
    """Use the local OS folder chooser where a GUI is available; users can always paste paths instead."""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        selected = filedialog.askdirectory(title={
            "comfyui": "选择 ComfyUI 安装目录（包含 main.py）",
            "comfyui_workflows": "选择 ComfyUI 工作流目录",
            "tela": "选择 tela 安装目录",
        }[engine])
        root.destroy()
        return {"path": selected or "", "cancelled": not bool(selected)}
    except Exception as exc:
        raise ApiError(503, "NATIVE_FOLDER_PICKER_UNAVAILABLE", f"无法打开本机目录选择器，请在目录框中粘贴路径：{str(exc)[:200]}") from exc
