"""Additional MVP routes: P2 offline dry-run preview and trial feedback (T506)."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.db.base import get_db
from app.db.models import ModelVersion, Project, Shot, UserFeedback
from app.schemas.project import CompatibilityCheckRequest
from app.services.generation_dryrun import build_dry_run_request
from app.services.model_registry import compile_prompt_for

router = APIRouter(prefix="/api/v1")


def _compile_unsaved(db: Session, shot: Shot, model: ModelVersion) -> dict:
    """Compile a prompt preview inside a savepoint and roll back so compiled_prompts stays unchanged."""
    with db.begin_nested() as sp:
        item, _ = compile_prompt_for(db, shot, model, include_compatibility=True)
        sp.rollback()
    db.expire_all()
    return item


@router.post("/generation/preview")
def generation_preview(payload: CompatibilityCheckRequest, db: Session = Depends(get_db)):
    """Build offline dry-run HTTP request previews. Never sends network requests or writes rows."""
    shots: list[Shot] = []
    models: list[ModelVersion] = []
    for sid in dict.fromkeys(payload.shot_ids):
        s = db.get(Shot, sid)
        if not s:
            raise ApiError(404, "SHOT_NOT_FOUND", details={"shot_id": sid})
        shots.append(s)
    for mid in dict.fromkeys(payload.model_version_ids):
        m = db.get(ModelVersion, mid)
        if not m:
            raise ApiError(404, "MODEL_VERSION_NOT_FOUND", details={"model_version_id": mid})
        models.append(m)

    previews = []
    for s in shots:
        for m in models:
            item = _compile_unsaved(db, s, m)
            proj_name = s.project.name if s.project else ""
            previews.append({"shot_id": s.id, "model_version_id": m.id, **build_dry_run_request(m, s, item, proj_name)})
    return {"dry_run": True, "executed": False, "count": len(previews), "items": previews}


class FeedbackCreate(BaseModel):
    model_config = {"extra": "forbid"}
    project_id: str | None = None
    page_area: str = Field(default="general", max_length=60)
    category: str = Field(default="experience", pattern="^(bug|experience|model_fit|suggestion)$")
    rating: int | None = Field(default=None, ge=1, le=5)
    title: str = Field(default="", max_length=120)
    content: str = Field(min_length=2, max_length=5000)
    contact: str = Field(default="", max_length=120)


def _feedback_dict(r: UserFeedback) -> dict:
    return {
        "id": r.id, "project_id": r.project_id, "page_area": r.page_area, "category": r.category,
        "rating": r.rating, "title": r.title, "content": r.content, "contact": r.contact,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


@router.post("/feedback", status_code=201)
def create_feedback(payload: FeedbackCreate, db: Session = Depends(get_db)):
    if payload.project_id is not None and not db.get(Project, payload.project_id):
        raise ApiError(404, "PROJECT_NOT_FOUND")
    row = UserFeedback(**payload.model_dump())
    db.add(row)
    db.commit()
    db.refresh(row)
    return _feedback_dict(row)


@router.get("/feedback")
def list_feedback(limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)):
    rows = db.scalars(select(UserFeedback).order_by(UserFeedback.created_at.desc()).limit(limit)).all()
    return {"items": [_feedback_dict(r) for r in rows]}


@router.get("/feedback/export")
def export_feedback_markdown(db: Session = Depends(get_db)):
    rows = db.scalars(select(UserFeedback).order_by(UserFeedback.created_at.desc())).all()
    lines = ["# CinePilot 用户试用反馈汇总", ""]
    for i, r in enumerate(rows, 1):
        lines.append(f"## {i}. [{r.category}] {r.title or '无标题'}")
        lines.append(f"- 时间：{r.created_at.isoformat() if r.created_at else ''}　评分：{r.rating or '未填'}/5　页面：{r.page_area}")
        if r.contact:
            lines.append(f"- 联系方式：{r.contact}")
        lines.extend(["", r.content, ""])
    return Response(
        content="\n".join(lines).encode("utf-8-sig"),
        media_type="text/markdown",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote('CinePilot试用反馈.md')}"},
    )
