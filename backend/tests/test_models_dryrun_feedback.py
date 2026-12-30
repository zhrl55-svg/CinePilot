"""Tests for Runway gen4.5, Kling 3.0, Sora 2 shutdown evidence, dry-run P2 preview, and T506 feedback."""
from unittest.mock import patch

from app.adapters.video_models import Kling30Adapter, RunwayGen45Adapter, get_model_adapter


def test_runway_gen45_and_kling_30_adapters_and_seeds(client):
    models = client.get("/api/v1/model-versions").json()["items"]
    rw = next(m for m in models if m["provider"] == "runway" and m["model_key"] == "gen4.5")
    kl = next(m for m in models if m["provider"] == "kling" and m["model_key"] == "kling-3.0")

    assert rw["constraints"]["duration_ms_range"] == [2000, 10000]
    assert rw["constraints"]["aspect_ratios"] == ["16:9", "9:16"]
    assert rw["capabilities"]["native_audio"] is False  # verified absence in gen4.5 t2v schema

    assert kl["constraints"]["durations_ms"] == [i * 1000 for i in range(3, 16)]
    assert kl["constraints"]["aspect_ratios"] == ["16:9", "9:16", "1:1"]

    ev_rw = client.get(f"/api/v1/model-versions/{rw['id']}/evidence").json()["items"]
    assert any("docs.dev.runwayml.com/openapi.json" in e["source_url"] for e in ev_rw)
    ev_kl = client.get(f"/api/v1/model-versions/{kl['id']}/evidence").json()["items"]
    assert any("kling.ai/document-api" in e["source_url"] for e in ev_kl)

    pid = client.post("/api/v1/projects", json={"name": "RW/Kling 测试", "aspect_ratio": "16:9"}).json()["id"]
    s1 = client.post(f"/api/v1/projects/{pid}/shots", json={"order_index": 0, "start_ms": 0, "duration_ms": 6000, "action": "街头追逐"}).json()
    s2 = client.post(f"/api/v1/projects/{pid}/shots", json={"order_index": 1, "start_ms": 6000, "duration_ms": 4500, "action": "窗台特写"}).json()

    out = client.post("/api/v1/prompts/compile", json={"shot_ids": [s1["id"], s2["id"]], "model_version_ids": [rw["id"], kl["id"]]}).json()["items"]

    # Runway outputs promptText-compatible ratio & duration when whole seconds in [2,10]
    rw_s1 = next(i for i in out if i["shot_id"] == s1["id"] and i["model_version_id"] == rw["id"])
    assert rw_s1["template_version"] == "runway-gen4.5-v1"
    assert rw_s1["suggested_parameters"]["duration"] == 6
    assert rw_s1["suggested_parameters"]["ratio"] == "1280:720"

    # 4.5s -> Runway warns about whole-second duration
    rw_s2 = next(i for i in out if i["shot_id"] == s2["id"] and i["model_version_id"] == rw["id"])
    assert "duration" not in rw_s2["suggested_parameters"]
    assert any("DURATION_OUT_OF_RANGE" in w or "DURATION_NOT_WHOLE_SECOND" in w for w in rw_s2["warnings"])

    # Kling 3.0 outputs settings structure with aspect_ratio / duration / audio
    kl_s1 = next(i for i in out if i["shot_id"] == s1["id"] and i["model_version_id"] == kl["id"])
    st = kl_s1["suggested_parameters"]["settings"]
    assert kl_s1["suggested_parameters"]["endpoint_path"] == "/text-to-video/kling-3.0"
    assert st["aspect_ratio"] == "16:9" and st["duration"] == 6 and st["audio"] == "native" and st["multi_shot"] is False

    # Unit contract validation helpers
    assert RunwayGen45Adapter().validate({"duration_ms": 11000, "aspect_ratio": "1:1"}, {"constraints": {"duration_ms_range": [2000, 10000], "aspect_ratios": ["16:9", "9:16"]}})
    assert Kling30Adapter().validate({"duration_ms": 2500}, {"constraints": {"durations_ms": [3000, 4000]}})
    assert get_model_adapter("runway", "gen4.5") is not None and get_model_adapter("kling", "kling-3.0") is not None


def test_sora_2_shut_down_evidence_and_no_fake_capability(client):
    models = client.get("/api/v1/model-versions").json()["items"]
    sora = next(m for m in models if m["model_key"] == "sora-2")
    assert sora["verification_status"] == "deprecated"
    # Current usable capabilities must be null (None), never guessed as True
    assert all(v is None for v in sora["capabilities"].values())
    ev = client.get(f"/api/v1/model-versions/{sora['id']}/evidence").json()["items"]
    assert any("openai-openapi" in e["source_url"] and "September 24, 2026" in e["notes"] for e in ev)

    pid = client.post("/api/v1/projects", json={"name": "Sora 测试"}).json()["id"]
    s = client.post(f"/api/v1/projects/{pid}/shots", json={"order_index": 0, "start_ms": 0, "duration_ms": 8000, "action": "猫弹钢琴"}).json()
    comp = client.post("/api/v1/prompts/compile", json={"shot_ids": [s["id"]], "model_version_ids": [sora["id"]]}).json()["items"]
    assert comp[0]["template_version"] == "v1"  # generic fallback, no Sora adapter pretending active
    prev = client.post("/api/v1/generation/preview", json={"shot_ids": [s["id"]], "model_version_ids": [sora["id"]]}).json()["items"][0]
    assert prev["executable"] is False and prev["url"] is None


def test_dry_run_preview_never_sends_network_or_persists(client, db_session_factory):
    from sqlalchemy import func, select

    from app.db.models import CompiledPrompt

    models = client.get("/api/v1/model-versions").json()["items"]
    omni = next(m for m in models if m["model_key"] == "gemini-omni-1.2-flash")
    sd = next(m for m in models if "seedance" in m["model_key"])
    rw = next(m for m in models if m["provider"] == "runway")
    kl = next(m for m in models if m["provider"] == "kling")

    pid = client.post("/api/v1/projects", json={"name": "dry-run 测试"}).json()["id"]
    s = client.post(f"/api/v1/projects/{pid}/shots", json={"order_index": 0, "start_ms": 0, "duration_ms": 5000, "action": "无人机飞越海岸线"}).json()

    # Monkeypatch/block any HTTP client so test proves ZERO network calls are made
    import socket
    with patch("urllib.request.urlopen", side_effect=AssertionError("NETWORK_CALL_FORBIDDEN")) as mock_open, \
         patch.object(socket.socket, "connect", side_effect=AssertionError("SOCKET_FORBIDDEN")) as mock_sock:
        r = client.post("/api/v1/generation/preview", json={"shot_ids": [s["id"]], "model_version_ids": [omni["id"], sd["id"], rw["id"], kl["id"]]})
        assert r.status_code == 200, r.text
        assert mock_open.call_count == 0 and mock_sock.call_count == 0

    data = r.json()
    assert data["dry_run"] is True and data["executed"] is False and data["count"] == 4
    by_url = {item["url"]: item for item in data["items"]}
    assert "generativelanguage.googleapis.com/v1beta/interactions" in next(u for u in by_url if u and "googleapis" in u)
    rw_item = next(i for i in data["items"] if i["url"] and "runwayml" in i["url"])
    assert rw_item["headers"]["X-Runway-Version"] == "2024-11-06"
    assert rw_item["headers"]["Authorization"] == "Bearer <RUNWAY_API_KEY_PLACEHOLDER>"  # no real secret
    assert "<" in rw_item["headers"]["Authorization"]  # placeholder only
    assert all(i["billable"] is False and i["dry_run"] is True for i in data["items"])

    # Zero persisted compiled_prompts rows created by preview
    with db_session_factory() as db:
        assert db.scalar(select(func.count(CompiledPrompt.id))) == 0


def test_feedback_crud_and_export(client):
    r1 = client.post("/api/v1/feedback", json={"category": "model_fit", "rating": 4, "title": "希望增加竖屏比例", "content": "Seedance 的 9:16 导出很顺畅", "page_area": "models"})
    assert r1.status_code == 201 and r1.json()["rating"] == 4
    r2 = client.post("/api/v1/feedback", json={"category": "bug", "content": "重排时界面没刷新"})
    assert r2.status_code == 201

    assert client.post("/api/v1/feedback", json={"content": "短"}).status_code == 422
    assert client.post("/api/v1/feedback", json={"project_id": "not-exist", "content": "测试关联项目不存在"}).status_code == 404

    items = client.get("/api/v1/feedback").json()["items"]
    assert len(items) == 2
    md = client.get("/api/v1/feedback/export")
    assert md.status_code == 200 and "用户试用反馈汇总" in md.content.decode("utf-8-sig")
