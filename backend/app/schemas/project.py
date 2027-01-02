from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    project_type: Literal["music_video", "advertisement", "short_film"] = "music_video"
    aspect_ratio: Literal["16:9", "9:16", "1:1"] = "16:9"
    target_duration_ms: int = Field(default=30000, ge=1000, le=3600000)
    language: str = "zh-CN"


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    project_type: Literal["music_video", "advertisement", "short_film"] | None = None
    aspect_ratio: Literal["16:9", "9:16", "1:1"] | None = None
    target_duration_ms: int | None = Field(default=None, ge=1000, le=3600000)
    language: str | None = None


class ProjectRead(ProjectCreate):
    model_config = ConfigDict(from_attributes=True)
    id: str
    status: str
    revision: int
    created_at: datetime
    updated_at: datetime


class ScriptCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_type: Literal["lyrics", "script", "advertisement", "custom"] = "script"
    content: str = Field(min_length=1, max_length=100000)


class ShotCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scene_id: str | None = None
    character_ids: list[str] = Field(default_factory=list)
    prop_ids: list[str] = Field(default_factory=list)
    order_index: int = Field(ge=0)
    name: str = Field(default="", max_length=80)
    start_ms: int = Field(ge=0)
    duration_ms: int = Field(gt=0, le=600000)
    shot_size: str = "medium"
    camera_angle: str = "eye_level"
    camera_motion: str = "static"
    action: str = Field(min_length=1)
    narrative_purpose: str = ""
    director_notes: str = ""


class ShotRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str
    scene_id: str | None = None
    character_ids: list[str] = Field(default_factory=list)
    prop_ids: list[str] = Field(default_factory=list)
    order_index: int
    name: str = ""
    start_ms: int
    duration_ms: int
    shot_size: str
    camera_angle: str
    camera_motion: str
    action: str
    narrative_purpose: str
    director_notes: str
    review_status: Literal["pending", "approved", "revision"] = "pending"
    review_note: str = ""
    version: int
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ShotChanges(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=80)
    scene_id: str | None = None
    character_ids: list[str] | None = None
    prop_ids: list[str] | None = None
    start_ms: int | None = Field(default=None, ge=0)
    duration_ms: int | None = Field(default=None, gt=0, le=600000)
    shot_size: str | None = None
    camera_angle: str | None = None
    camera_motion: str | None = None
    action: str | None = Field(default=None, min_length=1)
    narrative_purpose: str | None = None
    director_notes: str | None = None
    review_status: Literal["pending", "approved", "revision"] | None = None
    review_note: str | None = None


class ShotPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)
    changes: ShotChanges


class ShotOrderPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shot_ids: list[str] = Field(min_length=1, max_length=500)
    expected_project_revision: int = Field(ge=1)
    recalculate_timeline: bool = True


class CharacterBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    description: str = ""
    appearance: dict[str, Any] = Field(default_factory=dict)
    wardrobe: dict[str, Any] = Field(default_factory=dict)
    locked_fields: list[str] = Field(default_factory=list)


class CharacterCreate(CharacterBase):
    pass


class CharacterUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = None
    appearance: dict[str, Any] | None = None
    wardrobe: dict[str, Any] | None = None
    locked_fields: list[str] | None = None
    force: bool = False  # 修改锁定字段时需显式 force=True


class CharacterRead(CharacterBase):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str
    created_at: datetime
    updated_at: datetime


class SceneBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    location: str = ""
    description: str = ""
    environment: dict[str, Any] = Field(default_factory=dict)
    lighting: dict[str, Any] = Field(default_factory=dict)
    locked_fields: list[str] = Field(default_factory=list)


class SceneCreate(SceneBase):
    pass


class SceneUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    location: str | None = None
    description: str | None = None
    environment: dict[str, Any] | None = None
    lighting: dict[str, Any] | None = None
    locked_fields: list[str] | None = None
    force: bool = False


class SceneRead(SceneBase):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str
    created_at: datetime
    updated_at: datetime


class PropBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    category: str = Field(default="prop", max_length=40)
    description: str = ""
    design: dict[str, str] = Field(default_factory=dict)
    locked_fields: list[str] = Field(default_factory=list)


class PropRead(PropBase):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str
    asset_code: str
    created_at: datetime
    updated_at: datetime


class PropUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    category: str | None = Field(default=None, max_length=40)
    description: str | None = None
    design: dict[str, str] | None = None
    locked_fields: list[str] | None = None


class ConsistencyCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shot_ids: list[str] | None = None


class CompatibilityCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shot_ids: list[str] = Field(min_length=1, max_length=100)
    model_version_ids: list[str] = Field(min_length=1, max_length=20)


class CompileRequest(CompatibilityCheckRequest):
    include_compatibility: bool = True


class StoryboardJobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    script_revision_id: str | None = None
    strategy: Literal["story_scene_shot"] = "story_scene_shot"
    target_shot_count: int = Field(default=12, ge=1, le=100)
    preserve_existing: bool = True
    provider: Literal["mock", "openai_compatible"] | None = None
    auto_create_assets: bool = True


class ShotRestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)


class EvidenceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    capability_key: str = Field(min_length=1, max_length=80)
    source_url: str = Field(min_length=1, max_length=800)
    source_type: str = Field(default="official_doc", max_length=40)
    notes: str = ""
