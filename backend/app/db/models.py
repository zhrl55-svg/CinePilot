import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def uid() -> str:
    return str(uuid.uuid4())


def now() -> datetime:
    return datetime.now(UTC)


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(80))
    project_type: Mapped[str] = mapped_column(String(30), default="music_video")
    aspect_ratio: Mapped[str] = mapped_column(String(10), default="16:9")
    target_duration_ms: Mapped[int] = mapped_column(Integer, default=30000)
    language: Mapped[str] = mapped_column(String(15), default="zh-CN")
    status: Mapped[str] = mapped_column(String(20), default="draft")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    shots: Mapped[list["Shot"]] = relationship(back_populates="project", cascade="all, delete-orphan", order_by="Shot.order_index")
    characters: Mapped[list["Character"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    scenes: Mapped[list["Scene"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    props: Mapped[list["Prop"]] = relationship(back_populates="project", cascade="all, delete-orphan")


class ScriptRevision(Base):
    __tablename__ = "script_revisions"
    __table_args__ = (UniqueConstraint("project_id", "revision_no", name="uq_script_project_revision"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    revision_no: Mapped[int] = mapped_column(Integer)
    input_type: Mapped[str] = mapped_column(String(30))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Character(Base):
    __tablename__ = "characters"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(Text, default="")
    appearance: Mapped[dict] = mapped_column("appearance_json", JSON, default=dict)
    wardrobe: Mapped[dict] = mapped_column("wardrobe_json", JSON, default=dict)
    locked_fields: Mapped[list] = mapped_column("locked_fields_json", JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    project: Mapped[Project] = relationship(back_populates="characters")


class Scene(Base):
    __tablename__ = "scenes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    location: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    environment: Mapped[dict] = mapped_column("environment_json", JSON, default=dict)
    lighting: Mapped[dict] = mapped_column("lighting_json", JSON, default=dict)
    locked_fields: Mapped[list] = mapped_column("locked_fields_json", JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    project: Mapped[Project] = relationship(back_populates="scenes")


class Prop(Base):
    __tablename__ = "props"
    __table_args__ = (UniqueConstraint("project_id", "asset_code", name="uq_props_project_asset_code"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    asset_code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(80))
    category: Mapped[str] = mapped_column(String(40), default="prop")
    description: Mapped[str] = mapped_column(Text, default="")
    design: Mapped[dict] = mapped_column("design_json", JSON, default=dict)
    locked_fields: Mapped[list] = mapped_column("locked_fields_json", JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    project: Mapped[Project] = relationship(back_populates="props")


class Shot(Base):
    __tablename__ = "shots"
    __table_args__ = (
        Index("ix_shots_project_order", "project_id", "order_index"),
        CheckConstraint("start_ms >= 0", name="ck_shots_start_ms_nonneg"),
        CheckConstraint("duration_ms > 0", name="ck_shots_duration_pos"),
        CheckConstraint("version >= 1", name="ck_shots_version_min"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    scene_id: Mapped[str | None] = mapped_column(ForeignKey("scenes.id", ondelete="SET NULL"), nullable=True)
    order_index: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(80), default="", server_default="")
    start_ms: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=5000)
    shot_size: Mapped[str] = mapped_column(String(40), default="medium")
    camera_angle: Mapped[str] = mapped_column(String(40), default="eye_level")
    camera_motion: Mapped[str] = mapped_column(String(60), default="static")
    action: Mapped[str] = mapped_column(Text)
    narrative_purpose: Mapped[str] = mapped_column(Text, default="")
    director_notes: Mapped[str] = mapped_column(Text, default="")
    review_status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    review_note: Mapped[str] = mapped_column(Text, default="", server_default="")
    selected_video_source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    selected_video_job_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    selected_video_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    project: Mapped[Project] = relationship(back_populates="shots")
    scene: Mapped[Scene | None] = relationship()
    characters: Mapped[list["Character"]] = relationship("Character", secondary="shot_characters")
    props: Mapped[list["Prop"]] = relationship("Prop", secondary="shot_props")
    reference_images: Mapped[list["ShotReferenceImage"]] = relationship(
        "ShotReferenceImage", cascade="all, delete-orphan", order_by="ShotReferenceImage.order_index",
    )


class ShotReferenceImage(Base):
    """Per-shot reference images (one or many) used for image-conditioned generation and continuity."""
    __tablename__ = "shot_reference_images"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    shot_id: Mapped[str] = mapped_column(ForeignKey("shots.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20), default="reference")  # reference | first_frame | last_frame
    order_index: Mapped[int] = mapped_column(Integer, default=0)
    original_name: Mapped[str] = mapped_column(String(255), default="")
    stored_path: Mapped[str] = mapped_column(Text)
    mime_type: Mapped[str] = mapped_column(String(40), default="image/png")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(Text, default="")
    vision_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AssetImage(Base):
    """A confirmed or candidate visual image for a project character or scene."""
    __tablename__ = "asset_images"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    asset_type: Mapped[str] = mapped_column(String(20), index=True)  # character | scene
    asset_id: Mapped[str] = mapped_column(String(36), index=True)
    original_name: Mapped[str] = mapped_column(String(255), default="")
    stored_path: Mapped[str] = mapped_column(Text)
    mime_type: Mapped[str] = mapped_column(String(40), default="image/png")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    prompt: Mapped[str] = mapped_column(Text, default="")
    is_confirmed: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AssetImageGenerationJob(Base):
    __tablename__ = "asset_image_generation_jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    asset_type: Mapped[str] = mapped_column(String(20))
    asset_id: Mapped[str] = mapped_column(String(36), index=True)
    prompt_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    prompt: Mapped[str] = mapped_column(Text)
    width: Mapped[int] = mapped_column(Integer, default=768)
    height: Mapped[int] = mapped_column(Integer, default=1024)
    seed: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_image_id: Mapped[str | None] = mapped_column(ForeignKey("asset_images.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ShotCharacter(Base):
    __tablename__ = "shot_characters"
    shot_id: Mapped[str] = mapped_column(ForeignKey("shots.id", ondelete="CASCADE"), primary_key=True)
    character_id: Mapped[str] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True)
    role_note: Mapped[str] = mapped_column(Text, default="")


class ShotProp(Base):
    __tablename__ = "shot_props"
    shot_id: Mapped[str] = mapped_column(ForeignKey("shots.id", ondelete="CASCADE"), primary_key=True)
    prop_id: Mapped[str] = mapped_column(ForeignKey("props.id", ondelete="CASCADE"), primary_key=True)
    role_note: Mapped[str] = mapped_column(Text, default="")


class ModelVersion(Base):
    __tablename__ = "model_versions"
    __table_args__ = (UniqueConstraint("provider", "model_key", "version_label", name="uq_model_version_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    provider: Mapped[str] = mapped_column(String(80))
    model_key: Mapped[str] = mapped_column(String(80))
    version_label: Mapped[str] = mapped_column(String(80))
    support_level: Mapped[str] = mapped_column(String(30), default="prompt_export")
    verification_status: Mapped[str] = mapped_column(String(20), default="unverified")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    documentation_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    capabilities: Mapped[dict] = mapped_column("capability_json", JSON, default=dict)
    constraints: Mapped[dict] = mapped_column("constraints_json", JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class CompiledPrompt(Base):
    __tablename__ = "compiled_prompts"
    __table_args__ = (Index("ix_compiled_shot_created", "shot_id", "created_at"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    shot_id: Mapped[str] = mapped_column(ForeignKey("shots.id", ondelete="CASCADE"), index=True)
    model_version_id: Mapped[str] = mapped_column(ForeignKey("model_versions.id", ondelete="CASCADE"), index=True)
    template_version: Mapped[str] = mapped_column(String(20), default="v1")
    shot_snapshot: Mapped[dict] = mapped_column("shot_snapshot_json", JSON, default=dict)
    positive_prompt: Mapped[str] = mapped_column(Text)
    negative_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    required_assets: Mapped[list] = mapped_column("required_assets_json", JSON, default=list)
    suggested_parameters: Mapped[dict] = mapped_column("suggested_parameters_json", JSON, default=dict)
    warnings: Mapped[list] = mapped_column("warnings_json", JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ShotRevision(Base):
    __tablename__ = "shot_revisions"
    __table_args__ = (
        UniqueConstraint("shot_id", "revision_no", name="uq_shot_revision_no"),
        Index("ix_shot_revisions_shot_rev", "shot_id", "revision_no"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    shot_id: Mapped[str] = mapped_column(ForeignKey("shots.id", ondelete="CASCADE"), index=True)
    revision_no: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column("snapshot_json", JSON, default=dict)
    change_reason: Mapped[str] = mapped_column(String(200), default="manual_edit")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AIJob(Base):
    __tablename__ = "ai_jobs"
    __table_args__ = (
        UniqueConstraint("project_id", "idempotency_key", name="uq_job_project_idempotency"),
        Index("ix_ai_jobs_project_status", "project_id", "status"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    job_type: Mapped[str] = mapped_column(String(40), default="storyboard_generate")
    status: Mapped[str] = mapped_column(String(20), default="queued")
    input_hash: Mapped[str] = mapped_column(String(80), default="")
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    request_payload: Mapped[dict] = mapped_column("request_payload_json", JSON, default=dict)
    result: Mapped[dict | None] = mapped_column("result_json", JSON, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancel_requested: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ModelCapabilityEvidence(Base):
    __tablename__ = "model_capability_evidence"
    __table_args__ = (Index("ix_evidence_model_key", "model_version_id", "capability_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    model_version_id: Mapped[str] = mapped_column(ForeignKey("model_versions.id", ondelete="CASCADE"), index=True)
    capability_key: Mapped[str] = mapped_column(String(80))
    source_url: Mapped[str] = mapped_column(String(800))
    source_type: Mapped[str] = mapped_column(String(40), default="official_doc")
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class UserFeedback(Base):
    __tablename__ = "user_feedback"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True)
    page_area: Mapped[str] = mapped_column(String(60), default="general")
    category: Mapped[str] = mapped_column(String(40), default="experience")  # bug / experience / model_fit / suggestion
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    title: Mapped[str] = mapped_column(String(120), default="")
    content: Mapped[str] = mapped_column(Text)
    contact: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ComfyWorkflowTemplate(Base):
    __tablename__ = "comfy_workflow_templates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(120))
    model_family: Mapped[str] = mapped_column(String(60), default="custom")  # minimax_h3 / ltx23 / custom
    source_format: Mapped[str] = mapped_column(String(20), default="api")  # api / canvas
    workflow_json: Mapped[dict] = mapped_column("workflow_json", JSON, default=dict)  # API-format canonical graph
    slot_mapping: Mapped[dict] = mapped_column("slot_mapping", JSON, default=dict)  # prompt -> {node_id, field}, width, height, length, seed, negative_prompt
    cloud_risk_nodes: Mapped[list] = mapped_column(JSON, default=list)
    is_preset: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class TelaJob(Base):
    __tablename__ = "tela_jobs"
    __table_args__ = (Index("ix_tela_jobs_project_status", "project_id", "status"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    shot_id: Mapped[str] = mapped_column(ForeignKey("shots.id", ondelete="CASCADE"), index=True)
    mode: Mapped[str] = mapped_column(String(20), default="t2va")  # t2va / ref2va
    remote_video_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued/running/succeeded/failed/cancelled
    progress: Mapped[int] = mapped_column(Integer, default=0)
    compiled_prompt_text: Mapped[str] = mapped_column(Text, default="")
    request_payload: Mapped[dict] = mapped_column(JSON, default=dict)  # what was sent to POST /v1/videos
    shot_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    result_files: Mapped[list] = mapped_column(JSON, default=list)  # [{filename, local_path, media_type, kind, download_url}]
    output_dir: Mapped[str | None] = mapped_column(String(500), nullable=True)  # optional user-chosen folder for the downloaded mp4
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ComfyJob(Base):
    __tablename__ = "comfy_jobs"
    __table_args__ = (Index("ix_comfy_jobs_project_status", "project_id", "status"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    shot_id: Mapped[str] = mapped_column(ForeignKey("shots.id", ondelete="CASCADE"), index=True)
    template_id: Mapped[str | None] = mapped_column(ForeignKey("comfy_workflow_templates.id", ondelete="SET NULL"), nullable=True)
    prompt_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued/running/succeeded/failed/cancelled
    submitted_workflow: Mapped[dict] = mapped_column(JSON, default=dict)
    compiled_prompt_text: Mapped[str] = mapped_column(Text, default="")
    shot_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_files: Mapped[list] = mapped_column(JSON, default=list)  # [{filename, local_path, media_type, kind}]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
