import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.db import models  # noqa: F401
from app.db.base import Base, get_db
from app.main import app
from app.services.comfyui import ensure_local_model_seeds
from app.services.model_registry import ensure_seed_models
from app.services.tela import ensure_tela_model_seeds


@pytest.fixture(autouse=True)
def _isolate_llm_config(tmp_path, monkeypatch):
    """Never read the developer's real backend/data/llm_config.json in tests (prevents real LLM calls)."""
    import app.adapters.llm as llm_mod
    monkeypatch.setattr(llm_mod, "_llm_config_path", lambda: tmp_path / "llm_config_isolated.json")
    import app.services.shot_refs as refs_mod
    monkeypatch.setattr(refs_mod, "refs_root", lambda: tmp_path / "shot_refs")


@pytest.fixture()
def db_session_factory(tmp_path):
    db_file = tmp_path / "test.db"
    engine = create_engine("sqlite:///" + str(db_file), connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk(conn, _rec):
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as s:
        ensure_seed_models(s)
        ensure_local_model_seeds(s)
        ensure_tela_model_seeds(s)
    yield factory
    engine.dispose()


@pytest.fixture()
def client(db_session_factory, monkeypatch):
    import app.main as main_mod
    monkeypatch.setattr(main_mod, "SessionLocal", db_session_factory)

    def override_get_db():
        with db_session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
