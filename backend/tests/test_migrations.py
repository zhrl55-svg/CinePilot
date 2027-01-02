"""Alembic migration tests on temporary databases (never touches backend/cinepilot.db)."""
from pathlib import Path

import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory

from alembic import command

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _cfg(url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def test_alembic_upgrade_downgrade_upgrade_clean_db(tmp_path, monkeypatch):
    db_path = tmp_path / "mig_clean.db"
    url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    # alembic/env.py reads app.settings.settings (env_file/env var); patch Settings instance directly via env
    from app import settings as settings_mod
    monkeypatch.setattr(settings_mod.settings, "database_url", url)

    command.upgrade(_cfg(url), "head")
    eng = sa.create_engine(url)
    with eng.connect() as conn:
        names = set(sa.inspect(conn).get_table_names())
        assert {"projects", "shots", "characters", "scenes", "shot_characters", "model_versions", "compiled_prompts", "script_revisions", "shot_revisions", "ai_jobs", "model_capability_evidence", "user_feedback", "comfy_workflow_templates", "comfy_jobs", "tela_jobs", "shot_reference_images"} <= names
        ver = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
        assert ver == ScriptDirectory.from_config(_cfg(url)).get_current_head()

    command.downgrade(_cfg(url), "0001")
    with eng.connect() as conn:
        names = set(sa.inspect(conn).get_table_names())
        assert "compiled_prompts" not in names and "characters" not in names and "ai_jobs" not in names
        assert "shots" in names and "projects" in names

    command.upgrade(_cfg(url), "head")
    with eng.connect() as conn:
        assert "compiled_prompts" in sa.inspect(conn).get_table_names() and "ai_jobs" in sa.inspect(conn).get_table_names()
    eng.dispose()


def test_alembic_0001_metadata_create_all_then_0002_idempotent(tmp_path, monkeypatch):
    """Simulate the exact legacy 0001 schema (as in existing user cinepilot.db) and upgrade to 0002."""
    db_path = tmp_path / "legacy.db"
    url = f"sqlite:///{db_path.as_posix()}"
    eng = sa.create_engine(url)
    with eng.begin() as conn:
        conn.execute(sa.text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        conn.execute(sa.text("INSERT INTO alembic_version (version_num) VALUES ('0001')"))
        conn.execute(sa.text("CREATE TABLE projects (id VARCHAR(36) PRIMARY KEY, name VARCHAR(80) NOT NULL, project_type VARCHAR(30) NOT NULL, aspect_ratio VARCHAR(10) NOT NULL, target_duration_ms INTEGER NOT NULL, language VARCHAR(15) NOT NULL, status VARCHAR(20) NOT NULL, revision INTEGER NOT NULL, created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL)"))
        conn.execute(sa.text("CREATE TABLE script_revisions (id VARCHAR(36) PRIMARY KEY, project_id VARCHAR(36) NOT NULL, revision_no INTEGER NOT NULL, input_type VARCHAR(30) NOT NULL, content TEXT NOT NULL, created_at DATETIME NOT NULL)"))
        conn.execute(sa.text("CREATE TABLE shots (id VARCHAR(36) PRIMARY KEY, project_id VARCHAR(36) NOT NULL, order_index INTEGER NOT NULL, start_ms INTEGER NOT NULL, duration_ms INTEGER NOT NULL, shot_size VARCHAR(40) NOT NULL, camera_angle VARCHAR(40) NOT NULL, camera_motion VARCHAR(60) NOT NULL, action TEXT NOT NULL, narrative_purpose TEXT NOT NULL, director_notes TEXT NOT NULL, version INTEGER NOT NULL)"))
        conn.execute(sa.text("CREATE TABLE model_versions (id VARCHAR(36) PRIMARY KEY, provider VARCHAR(80) NOT NULL, model_key VARCHAR(80) NOT NULL, version_label VARCHAR(80) NOT NULL, verification_status VARCHAR(20) NOT NULL, capabilities JSON NOT NULL)"))
        conn.execute(sa.text("INSERT INTO projects (id,name,project_type,aspect_ratio,target_duration_ms,language,status,revision,created_at,updated_at) VALUES ('p1','保留项目','music_video','16:9',30000,'zh-CN','draft',1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"))
        conn.execute(sa.text("INSERT INTO shots (id,project_id,order_index,start_ms,duration_ms,shot_size,camera_angle,camera_motion,action,narrative_purpose,director_notes,version) VALUES ('s1','p1',0,0,5000,'medium','eye_level','static','保留镜头','','',1)"))

    from app import settings as settings_mod
    monkeypatch.setattr(settings_mod.settings, "database_url", url)
    command.upgrade(_cfg(url), "head")

    with eng.connect() as conn:
        assert conn.execute(sa.text("SELECT name FROM projects WHERE id='p1'")).scalar() == "保留项目"
        assert conn.execute(sa.text("SELECT action FROM shots WHERE id='s1'")).scalar() == "保留镜头"
        cols = {c["name"] for c in sa.inspect(conn).get_columns("shots")}
        assert {"scene_id", "created_at", "updated_at", "selected_video_source", "selected_video_job_id", "selected_video_filename"} <= cols
        ver = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
        assert ver == ScriptDirectory.from_config(_cfg(url)).get_current_head()
    eng.dispose()
