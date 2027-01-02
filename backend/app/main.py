from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import OperationalError, ProgrammingError

from app.api.comfy_routes import router as comfy_router
from app.api.asset_image_routes import router as asset_image_router
from app.api.errors import register_error_handlers
from app.api.extra_routes import router as extra_router
from app.api.llm_routes import router as llm_router
from app.api.local_engine_routes import router as local_engine_router
from app.api.lifecycle_routes import router as lifecycle_router
from app.api.mv_routes import router as mv_router
from app.api.routes import router
from app.api.security import SecurityMiddleware
from app.api.shot_ref_routes import router as shot_ref_router
from app.api.support_routes import router as support_router
from app.api.tela_routes import router as tela_router
from app.db.base import SessionLocal
from app.services.comfyui import ensure_local_model_seeds
from app.services.model_registry import ensure_seed_models
from app.services.local_engine_settings import load_local_engine_settings
from app.services.lifecycle import shutdown_managed_services, shutdown_state
from app.services.tela import ensure_tela_model_seeds
from app.settings import settings


@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ARG001
    load_local_engine_settings()
    try:
        with SessionLocal() as db:
            ensure_seed_models(db)
            ensure_local_model_seeds(db)
            ensure_tela_model_seeds(db)
    except (OperationalError, ProgrammingError):
        # Database not yet migrated (alembic upgrade head still pending): skip seed without blocking startup.
        pass
    yield
    shutdown_managed_services()


app = FastAPI(title="CinePilot API", version="0.3.0", lifespan=lifespan)
app.add_middleware(SecurityMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[x.strip() for x in settings.cors_origins.split(",")],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["*"],
)
register_error_handlers(app)
app.include_router(router)
app.include_router(extra_router)
app.include_router(comfy_router)
app.include_router(asset_image_router)
app.include_router(tela_router)
app.include_router(mv_router)
app.include_router(llm_router)
app.include_router(local_engine_router)
app.include_router(lifecycle_router)
app.include_router(support_router)
app.include_router(shot_ref_router)


@app.middleware("http")
async def reject_writes_during_shutdown(request, call_next):
    if shutdown_state()["requested"] and request.method not in ("GET", "HEAD", "OPTIONS"):
        return JSONResponse({"error": {"code": "SHUTTING_DOWN", "message": "后端正在退出"}}, status_code=503)
    return await call_next(request)

# A built frontend can be served by the local API process for a single-origin
# desktop-style install. Development still uses Vite on port 5173.
frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
frontend_index = frontend_dist / "index.html"
frontend_assets = frontend_dist / "assets"
if frontend_index.is_file():
    if frontend_assets.is_dir():
        app.mount("/assets", StaticFiles(directory=frontend_assets), name="frontend-assets")

    @app.get("/", include_in_schema=False)
    def serve_frontend_index():
        return FileResponse(frontend_index)

    @app.get("/{asset_path:path}", include_in_schema=False)
    def serve_frontend(asset_path: str):
        if asset_path == "api" or asset_path.startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)

        candidate = (frontend_dist / asset_path).resolve()
        if candidate.is_relative_to(frontend_dist.resolve()) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(frontend_index)
