import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

# Well-known error codes with human-readable default messages (Chinese for the UI).
MESSAGES = {
    "PROJECT_NOT_FOUND": "项目不存在",
    "SCRIPT_NOT_FOUND": "剧本修订不存在",
    "SHOT_NOT_FOUND": "镜头不存在",
    "CHARACTER_NOT_FOUND": "角色不存在",
    "SCENE_NOT_FOUND": "场景不存在",
    "MODEL_VERSION_NOT_FOUND": "模型版本不存在",
    "CHARACTER_IN_USE": "角色已被镜头引用，请先解除引用或确认强制删除",
    "SCENE_IN_USE": "场景已被镜头引用，请先解除引用或确认处理策略",
    "SHOT_VERSION_CONFLICT": "镜头已被其他修改更新，请刷新后重试",
    "PROJECT_REVISION_CONFLICT": "项目镜头顺序已被其他修改更新，请刷新后重试",
    "INVALID_SHOT_ORDER": "镜头排序列表无效：必须包含该项目全部镜头且不可重复",
    "CROSS_PROJECT_REFERENCE": "引用的角色或场景不属于当前项目",
    "INVALID_LOCKED_FIELD": "锁定属性字段不存在或格式无效",
    "INVALID_CHANGE_FIELD": "包含不允许修改或值为空的字段",
    "REVISION_NOT_FOUND": "指定的镜头历史版本不存在",
    "JOB_NOT_FOUND": "生成任务不存在",
    "JOB_NOT_RUNNABLE": "当前任务状态不可执行",
    "IDEMPOTENCY_CONFLICT": "相同 Idempotency-Key 已用于不同的请求体",
    "PROVIDER_CONFIG_ERROR": "LLM Provider 配置无效或未提供凭据",
    "UNAUTHORIZED": "缺少或无效的 API Token",
    "RATE_LIMIT_EXCEEDED": "请求过于频繁，请稍后再试",
    "PAYLOAD_TOO_LARGE": "请求体超过大小上限",
    "HTTP_ERROR": "请求失败",
    "VALIDATION_ERROR": "请求参数校验失败",
    "INTERNAL_ERROR": "服务器内部错误",
}


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, message: str | None = None, details: Any = None):
        super().__init__(message or MESSAGES.get(code, code))
        self.status_code = status_code
        self.code = code
        self.message = message or MESSAGES.get(code, code)
        self.details = details


def error_payload(code: str, message: str, details: Any, request_id: str) -> dict:
    return {"error": {"code": code, "message": message, "details": details, "request_id": request_id}}


def get_request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "") or request.headers.get("X-Request-ID") or str(uuid.uuid4())


def register_error_handlers(app: FastAPI) -> None:
    @app.middleware("http")
    async def attach_request_id(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response

    @app.exception_handler(ApiError)
    async def handle_api_error(request: Request, exc: ApiError):
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(exc.code, exc.message, exc.details, get_request_id(request)),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError):
        details = [
            {"loc": list(err.get("loc", [])), "msg": err.get("msg", "")}
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=error_payload("VALIDATION_ERROR", MESSAGES["VALIDATION_ERROR"], details, get_request_id(request)),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException):
        detail = exc.detail
        if isinstance(detail, str) and detail.isupper():
            code = detail
            message = MESSAGES.get(code, detail)
        else:
            code = "HTTP_ERROR"
            message = str(detail)
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(code, message, {"detail": detail}, get_request_id(request)),
        )
