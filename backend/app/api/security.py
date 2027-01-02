"""Local-first security middleware: optional Bearer auth, body size cap, sliding-window rate limiting (T504)."""
import threading
import time
import re
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.api.errors import error_payload
from app.image_limits import IMAGE_MULTIPART_OVERHEAD_BYTES, MAX_IMAGE_BYTES
from app.settings import settings

_RAW_IMAGE_UPLOAD = re.compile(r"/api/v1/(?:shots/[^/]+/reference-images|reference-images/[^/]+/replace)")
_ASSET_IMAGE_UPLOAD = re.compile(r"/api/v1/assets/(?:character|scene|prop)/[^/]+/images")


class SlidingWindowRateLimiter:
    def __init__(self, limit_per_minute: int = 600):
        self.limit = limit_per_minute
        self.hits: dict[str, deque[float]] = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - 60.0
        with self.lock:
            q = self.hits[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True

    def reset(self) -> None:
        with self.lock:
            self.hits.clear()


limiter = SlidingWindowRateLimiter(settings.rate_limit_per_minute)


class SecurityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or getattr(request.state, "request_id", "")
        path = request.url.path

        # Health endpoint and CORS preflight remain open so local dev / probes work normally.
        is_public = path.endswith("/health") or request.method == "OPTIONS"

        if settings.auth_enabled and not is_public:
            token = request.headers.get("Authorization", "")
            expected = f"Bearer {settings.api_auth_token}" if settings.api_auth_token else ""
            import secrets as _secrets
            if not expected or not _secrets.compare_digest(token, expected):
                return JSONResponse(
                    status_code=401,
                    content=error_payload("UNAUTHORIZED", "缺少或无效的 API Token", None, request_id),
                )

        if settings.rate_limit_enabled and not is_public:
            client_ip = request.client.host if request.client else "local"
            limiter.limit = settings.rate_limit_per_minute
            if not limiter.allow(client_ip):
                return JSONResponse(
                    status_code=429,
                    content=error_payload("RATE_LIMIT_EXCEEDED", "请求过于频繁，请稍后再试", {"limit_per_minute": settings.rate_limit_per_minute}, request_id),
                    headers={"Retry-After": "60"},
                )

        cl = request.headers.get("Content-Length")
        # Image routes validate the file itself against the shared 25 MiB limit.
        limit = settings.max_body_bytes
        if request.method == "POST" and _RAW_IMAGE_UPLOAD.fullmatch(path):
            limit = MAX_IMAGE_BYTES
        elif request.method == "POST" and _ASSET_IMAGE_UPLOAD.fullmatch(path):
            limit = MAX_IMAGE_BYTES + IMAGE_MULTIPART_OVERHEAD_BYTES
        if cl and cl.isdigit() and int(cl) > limit:
            return JSONResponse(
                status_code=413,
                content=error_payload("PAYLOAD_TOO_LARGE", "请求体超过大小上限", {"max_body_bytes": limit}, request_id),
            )

        return await call_next(request)
