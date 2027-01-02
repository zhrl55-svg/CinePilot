"""Local-only manual shutdown controls for the CinePilot launcher."""
import ipaddress
from urllib.parse import urlsplit

from fastapi import APIRouter, BackgroundTasks, Request
from pydantic import BaseModel, ConfigDict

from app.api.errors import ApiError
from app.services.lifecycle import prepare_shutdown, shutdown_state, signal_shutdown

router = APIRouter(prefix="/api/v1/system")


def _loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return False


def _local_control(request: Request) -> None:
    if not request.client or not _loopback(request.client.host) or not _loopback(request.url.hostname):
        raise ApiError(403, "LOCAL_CONTROL_ONLY", "退出操作仅允许本机访问")
    origin = request.headers.get("origin")
    if origin:
        parsed = urlsplit(origin)
        if parsed.scheme not in ("http", "https") or not _loopback(parsed.hostname):
            raise ApiError(403, "LOCAL_CONTROL_ONLY", "退出操作仅允许本机页面调用")
    if request.method == "POST" and request.headers.get("X-CinePilot-Control") != "shutdown":
        raise ApiError(403, "CONTROL_HEADER_REQUIRED", "缺少本机退出控制请求头")


class ShutdownRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: bool = False


@router.get("/shutdown")
def shutdown_status(request: Request):
    _local_control(request)
    return shutdown_state()


@router.post("/shutdown", status_code=202)
def shutdown_backend(payload: ShutdownRequest, request: Request, background_tasks: BackgroundTasks):
    _local_control(request)
    if not payload.confirm:
        raise ApiError(400, "CONFIRMATION_REQUIRED", "请确认退出 CinePilot 后端")
    result = prepare_shutdown()
    if result.get("error"):
        raise ApiError(409, "SHUTDOWN_BLOCKED", result["error"], result.get("active"))
    background_tasks.add_task(signal_shutdown)
    return {"requested": True, "message": "后端正在正常退出"}
