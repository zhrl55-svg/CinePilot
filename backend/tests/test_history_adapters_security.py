"""Tests for F011 shot revisions, T406 verified model adapters & evidence (T402), T504 security."""
from app.adapters.video_models import GeminiOmniFlashAdapter, Seedance20Adapter, get_model_adapter


def test_shot_revision_history_and_restore(client):
    pid = client.post("/api/v1/projects", json={"name": "版本历史测试"}).json()["id"]
    sc = client.post(f"/api/v1/projects/{pid}/scenes", json={"name": "海边"}).json()
    ch = client.post(f"/api/v1/projects/{pid}/characters", json={"name": "阿星"}).json()
    s = client.post(f"/api/v1/projects/{pid}/shots", json={
        "order_index": 0, "start_ms": 0, "duration_ms": 4000, "action": "初版：站在沙滩", "scene_id": sc["id"], "character_ids": [ch["id"]],
    }).json()
    sid = s["id"]
    assert s["version"] == 1

    r2 = client.patch(f"/api/v1/shots/{sid}", json={"expected_version": 1, "changes": {"action": "二版：奔跑在沙滩", "duration_ms": 5000}}).json()
    assert r2["version"] == 2
    r3 = client.patch(f"/api/v1/shots/{sid}", json={"expected_version": 2, "changes": {"action": "三版：跳进海浪"}}).json()
    assert r3["version"] == 3

    revs = client.get(f"/api/v1/shots/{sid}/revisions").json()["items"]
    assert [r["revision_no"] for r in revs] == [3, 2, 1]

    # Restore v1: preserves current optimistic lock and creates new v4 snapshot (never rewrites history)
    restored = client.post(f"/api/v1/shots/{sid}/revisions/1/restore", json={"expected_version": 3})
    assert restored.status_code == 200
    body = restored.json()
    assert body["action"] == "初版：站在沙滩" and body["duration_ms"] == 4000 and body["version"] == 4
    assert body["scene_id"] == sc["id"] and body["character_ids"] == [ch["id"]]

    revs_after = client.get(f"/api/v1/shots/{sid}/revisions").json()["items"]
    assert [r["revision_no"] for r in revs_after] == [4, 3, 2, 1]
    assert revs_after[-1]["snapshot"]["action"] == "初版：站在沙滩"

    # Restore v2 again -> action 二版
    r_v2 = client.post(f"/api/v1/shots/{sid}/revisions/2/restore", json={"expected_version": 4}).json()
    assert r_v2["action"] == "二版：奔跑在沙滩" and r_v2["version"] == 5

    # Stale expected_version -> 409
    stale = client.post(f"/api/v1/shots/{sid}/revisions/1/restore", json={"expected_version": 2})
    assert stale.status_code == 409

    # Missing revision -> 404
    missing = client.post(f"/api/v1/shots/{sid}/revisions/999/restore", json={"expected_version": 5})
    assert missing.status_code == 404


def test_verified_model_adapters_and_evidence(client):
    models = client.get("/api/v1/model-versions").json()["items"]
    omni = next(m for m in models if m["model_key"] == "gemini-omni-1.2-flash")
    seedance = next(m for m in models if m["model_key"] == "doubao-seedance-2-0-260128")
    veo_old = next(m for m in models if "veo-3.1" in m["model_key"])

    # Evidence present with real official documentation URLs
    ev_omni = client.get(f"/api/v1/model-versions/{omni['id']}/evidence").json()["items"]
    assert len(ev_omni) >= 5 and all(e["source_url"].startswith("https://ai.google.dev/") for e in ev_omni)
    ev_sd = client.get(f"/api/v1/model-versions/{seedance['id']}/evidence").json()["items"]
    assert len(ev_sd) >= 5 and all("volcengine.com" in e["source_url"] for e in ev_sd)

    # Veo 3.1 Preview deprecated and null capabilities (never guesses)
    assert veo_old["verification_status"] == "deprecated"
    assert all(v is None for v in veo_old["capabilities"].values())

    # Add custom evidence record
    new_ev = client.post(f"/api/v1/model-versions/{omni['id']}/evidence", json={
        "capability_key": "resolutions", "source_url": "https://ai.google.dev/gemini-api/docs/omni#output-resolution", "notes": "补充核验条目",
    })
    assert new_ev.status_code == 201 and new_ev.json()["checked_at"] is not None
    # Non-http URL rejected
    assert client.post(f"/api/v1/model-versions/{omni['id']}/evidence", json={"capability_key": "x", "source_url": "javascript:alert(1)"}).status_code == 422

    # Model-specific compilation differs between models and preserves original shot
    pid = client.post("/api/v1/projects", json={"name": "适配器差异测试", "aspect_ratio": "9:16"}).json()["id"]
    s = client.post(f"/api/v1/projects/{pid}/shots", json={
        "order_index": 0, "start_ms": 0, "duration_ms": 5000, "action": "女孩在雨中撑伞旋转", "shot_size": "wide", "camera_motion": "dolly_in",
    }).json()

    comp = client.post("/api/v1/prompts/compile", json={"shot_ids": [s["id"]], "model_version_ids": [omni["id"], seedance["id"]]}).json()["items"]
    omni_out = next(i for i in comp if i["model_version_id"] == omni["id"])
    sd_out = next(i for i in comp if i["model_version_id"] == seedance["id"])

    assert omni_out["template_version"] == "omni-1.2-v1"
    assert sd_out["template_version"] == "seedance-2.0-v1"
    assert omni_out["positive_prompt"] != sd_out["positive_prompt"]
    # Omni suggested response_format has duration & 9:16 aspect_ratio
    rf = omni_out["suggested_parameters"]["response_format"]
    assert rf["duration"] == "5s" and rf["aspect_ratio"] == "9:16" and rf["type"] == "video"
    # Seedance suggested parameters match Ark API names (duration, ratio, resolution)
    assert sd_out["suggested_parameters"]["duration"] == 5 and sd_out["suggested_parameters"]["ratio"] == "9:16"

    # Deprecated model falls back to generic draft with warning, never adapter
    dep = client.post("/api/v1/prompts/compile", json={"shot_ids": [s["id"]], "model_version_ids": [veo_old["id"]]}).json()["items"]
    assert dep[0]["template_version"] == "v1" and any("通用提示词草稿" in w for w in dep[0]["warnings"])

    # Adapter contract unit checks: first/last frame over 10s warns for Omni
    ad = GeminiOmniFlashAdapter()
    warns = ad.validate({"duration_ms": 12000, "action": "首帧与尾帧过渡", "director_notes": ""}, {"constraints": {"first_last_frame_max_duration_ms": 10000}, "capabilities": {}})
    assert any("FIRST_LAST_FRAME" in w for w in warns)
    sd_ad = Seedance20Adapter()
    assert sd_ad.validate({"duration_ms": 3500, "action": "短镜头", "base_required_assets": []}, {"constraints": {"duration_ms_range": [4000, 15000]}})
    assert get_model_adapter("unknown", "nothing") is None

    # Original shot unchanged by compile
    after_s = client.get(f"/api/v1/projects/{pid}/shots").json()[0]
    assert after_s["duration_ms"] == 5000 and after_s["version"] == s["version"]


def test_security_auth_rate_limit_and_size_cap(client, monkeypatch):
    from app.api.security import limiter
    from app.settings import settings

    # 1. Auth disabled by default (local single-user UX unaffected)
    monkeypatch.setattr(settings, "auth_enabled", False)
    assert client.get("/api/v1/projects").status_code == 200

    # 2. Auth enabled -> 401 without token, 200 with Bearer token, health remains public
    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(settings, "api_auth_token", "local-test-token-123")
    assert client.get("/api/v1/projects").status_code == 401
    assert client.get("/api/v1/projects", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/v1/projects", headers={"Authorization": "Bearer local-test-token-123"}).status_code == 200
    assert client.get("/api/v1/health").status_code == 200

    # 3. Rate limit -> 429 when exceeded
    monkeypatch.setattr(settings, "auth_enabled", False)
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_per_minute", 5)
    limiter.reset()
    codes = [client.get("/api/v1/projects").status_code for _ in range(8)]
    assert 429 in codes and client.get("/api/v1/health").status_code == 200
    limiter.reset()
    monkeypatch.setattr(settings, "rate_limit_per_minute", 600)
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    limiter.reset()

    # 4. Oversized body -> 413
    monkeypatch.setattr(settings, "max_body_bytes", 100)
    r_big = client.post("/api/v1/projects", content=b"x" * 500, headers={"Content-Type": "application/json"})
    assert r_big.status_code == 413 and r_big.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_export_import_with_compiled_prompts_option(client):
    models = client.get("/api/v1/model-versions").json()["items"]
    omni = next(m for m in models if m["model_key"] == "gemini-omni-1.2-flash")
    pid = client.post("/api/v1/projects", json={"name": "快照往返测试"}).json()["id"]
    s = client.post(f"/api/v1/projects/{pid}/shots", json={"order_index": 0, "start_ms": 0, "duration_ms": 5000, "action": "星空下弹吉他"}).json()
    client.post("/api/v1/prompts/compile", json={"shot_ids": [s["id"]], "model_version_ids": [omni["id"]]})
    bundle = client.get(f"/api/v1/projects/{pid}/export?format=json").json()
    assert len(bundle["compiled_prompts"]) == 1

    imp = client.post("/api/v1/projects/import?include_prompts=true", json=bundle).json()
    assert imp["compiled_prompts_created"] == 1
    hist = client.get(f"/api/v1/projects/{imp['project']['id']}/compiled-prompts").json()
    assert len(hist) == 1 and "吉他" in hist[0]["positive_prompt"]
