import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.services.job_timing import utc_timestamp
from app.services.shot_visual_prompt import shot_prompt_mode


def make_shot(client):
    pid = client.post("/api/v1/projects", json={"name": "视觉流程"}).json()["id"]
    return client.post(f"/api/v1/projects/{pid}/shots", json={
        "order_index": 0, "start_ms": 0, "duration_ms": 5000, "action": "女孩推开木门",
    }).json()


@pytest.mark.parametrize("role,mode", [(None, "t2va"), ("reference", "ref2va"), ("first_frame", "fl2va"), ("last_frame", "fl2va")])
def test_generate_after_save_uses_image_role(client, db_session_factory, monkeypatch, role, mode):
    import app.services.shot_visual_prompt as visual
    from app.db.models import Shot

    shot = make_shot(client)
    sid = shot["id"]
    if role:
        data = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
        assert client.post(f"/api/v1/shots/{sid}/reference-images?filename=a.png&role={role}",
                           content=data, headers={"Content-Type": "image/png"}).status_code == 201
    assert client.get(f"/api/v1/shots/{sid}/compiled-prompt").json()["prompt"] == ""
    saved = client.patch(f"/api/v1/shots/{sid}", json={
        "expected_version": shot["version"], "changes": {"action": "女孩缓缓推开木门"},
    }).json()
    captured = {}

    class Provider:
        def complete_text(self, system, user, **kwargs):
            captured.update(json.loads(user))
            captured["system"] = system
            return "A young woman slowly pushes the wooden door open, moving her right hand forward."

    monkeypatch.setattr(visual, "get_effective_llm_settings", lambda: {"provider": "openai_compatible", "base_url": "test"})
    monkeypatch.setattr(visual, "get_llm_provider", lambda *_: Provider())
    monkeypatch.setattr("app.services.image_vision.ensure_refs_described", lambda *a, **k: (0, ""))
    result = client.post(f"/api/v1/shots/{sid}/generate-visual-prompt", json={"expected_version": saved["version"]})
    assert result.status_code == 200
    assert result.json()["visual_prompt_mode"] == mode
    assert captured["mode"] == mode and captured["action"] == "女孩缓缓推开木门"
    assert result.json()["director_notes"].startswith("A young woman")
    assert client.get(f"/api/v1/shots/{sid}/compiled-prompt").json()["has_visual_en"]
    with db_session_factory() as db:
        assert shot_prompt_mode(db, db.get(Shot, sid)) == mode


def test_utc_serialization_handles_sqlite_and_offsets():
    assert utc_timestamp(datetime(2027, 1, 2, 3, 4)) == "2027-01-02T03:04:00+00:00"
    assert utc_timestamp(datetime(2027, 1, 2, 11, 4, tzinfo=timezone(timedelta(hours=8)))) == "2027-01-02T03:04:00+00:00"
    assert utc_timestamp(None) is None
