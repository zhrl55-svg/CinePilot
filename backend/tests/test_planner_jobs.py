"""Tests for T203/T204/T502/T503: LLM abstraction, async jobs, idempotency, failure safety, 20-shot MV E2E."""
from app.adapters.llm import MockLLMProvider, OpenAICompatibleProvider, get_llm_provider
from app.services.planner import generate_storyboard_draft


def _proj_with_script(client, text, name="测试 MV", count=12):
    pid = client.post("/api/v1/projects", json={"name": name, "target_duration_ms": count * 4000}).json()["id"]
    r = client.post(f"/api/v1/projects/{pid}/scripts", json={"input_type": "lyrics", "content": text})
    return pid, r.json()["id"]


def test_llm_provider_factory_defaults_to_mock_and_requires_credentials(monkeypatch):
    from app.settings import settings
    monkeypatch.setattr(settings, "llm_provider", "mock")
    assert isinstance(get_llm_provider(), MockLLMProvider)

    # OpenAI provider requires explicit credentials; never sends anything when missing.
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "llm_api_key", "")
    import pytest

    from app.adapters.llm import LLMConfigError
    with pytest.raises(LLMConfigError):
        get_llm_provider()


def test_planner_retries_on_malformed_json_then_succeeds():
    provider = MockLLMProvider()
    draft = generate_storyboard_draft(provider, "[[MOCK_FLAKY_JSON]]\n星空下的约定。她在海边奔跑。", 3, max_retries=2)
    assert len(draft["shots"]) == 3
    assert draft["story_summary"]


def test_storyboard_job_preserve_draft_and_idempotency(client):
    script = "雨夜的城市霓虹闪烁。女孩撑着伞走过街口。她停下脚步仰望天空。远处传来歌声。"
    pid, sr_id = _proj_with_script(client, script, "幂等测试")
    # Existing shot to prove preserve_existing protects it
    existing = client.post(f"/api/v1/projects/{pid}/shots", json={"order_index": 0, "start_ms": 0, "duration_ms": 5000, "action": "原有镜头不应被覆盖"}).json()

    body = {"script_revision_id": sr_id, "target_shot_count": 6, "preserve_existing": True}
    r1 = client.post(f"/api/v1/projects/{pid}/storyboard-jobs", json=body, headers={"Idempotency-Key": "idem-001"})
    r2 = client.post(f"/api/v1/projects/{pid}/storyboard-jobs", json=body, headers={"Idempotency-Key": "idem-001"})
    assert r1.status_code == 202 and r2.status_code == 202
    assert r1.json()["job_id"] == r2.json()["job_id"]

    # Same key, different request body -> 409
    r3 = client.post(f"/api/v1/projects/{pid}/storyboard-jobs", json={**body, "target_shot_count": 7}, headers={"Idempotency-Key": "idem-001"})
    assert r3.status_code == 409 and r3.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

    jid = r1.json()["job_id"]
    job = client.get(f"/api/v1/jobs/{jid}").json()
    assert job["status"] == "succeeded" and job["result"]["applied"] is False
    assert len(job["result"]["shots"]) == 6

    # Original shots untouched before user apply
    shots_now = client.get(f"/api/v1/projects/{pid}/shots").json()
    assert len(shots_now) == 1 and shots_now[0]["id"] == existing["id"]

    # Explicit user apply (append)
    ap = client.post(f"/api/v1/jobs/{jid}/apply?mode=append")
    assert ap.status_code == 201 and ap.json()["created_count"] == 6
    assert len(client.get(f"/api/v1/projects/{pid}/shots").json()) == 7


def test_storyboard_job_malformed_json_and_timeout_keep_original_shots(client):
    for marker, expect_code in [("[[MOCK_INVALID_JSON]]", "STORYBOARD_VALIDATION_FAILED"), ("[[MOCK_TIMEOUT]]", "STORYBOARD_VALIDATION_FAILED")]:
        pid, sr_id = _proj_with_script(client, f"{marker}\n第一行歌词。第二行歌词。", "异常保护测试")
        original = client.post(f"/api/v1/projects/{pid}/shots", json={"order_index": 0, "start_ms": 0, "duration_ms": 4000, "action": "珍贵原稿镜头"}).json()

        r = client.post(f"/api/v1/projects/{pid}/storyboard-jobs", json={
            "script_revision_id": sr_id, "target_shot_count": 5, "preserve_existing": False,
        })
        assert r.status_code == 202
        job = client.get(f"/api/v1/jobs/{r.json()['job_id']}").json()
        assert job["status"] == "failed" and job["error"]["code"] == expect_code
        assert "result" not in job  # API_SPEC: result only appears on succeeded jobs

        # Original shots completely unchanged even though preserve_existing=False requested
        after = client.get(f"/api/v1/projects/{pid}/shots").json()
        assert len(after) == 1 and after[0]["id"] == original["id"] and after[0]["action"] == "珍贵原稿镜头"

        # Failed job cannot be applied
        assert client.post(f"/api/v1/jobs/{job['id']}/apply").status_code == 409


def test_queued_job_cancel_and_manual_run(client, monkeypatch):
    from app.settings import settings
    monkeypatch.setattr(settings, "storyboard_inline_jobs", False)
    pid, sr_id = _proj_with_script(client, "山路蜿蜒。月光洒满森林。旅人继续前行。", "排队取消测试")

    r1 = client.post(f"/api/v1/projects/{pid}/storyboard-jobs", json={"target_shot_count": 4})
    jid1 = r1.json()["job_id"]
    assert client.get(f"/api/v1/jobs/{jid1}").json()["status"] == "queued"
    cancelled = client.post(f"/api/v1/jobs/{jid1}/cancel")
    assert cancelled.json()["status"] == "cancelled"
    # Running an already cancelled job is rejected
    assert client.post(f"/api/v1/jobs/{jid1}/run").status_code == 409

    r2 = client.post(f"/api/v1/projects/{pid}/storyboard-jobs", json={"target_shot_count": 4})
    jid2 = r2.json()["job_id"]
    ran = client.post(f"/api/v1/jobs/{jid2}/run")
    assert ran.status_code == 200 and ran.json()["status"] == "succeeded"


def test_e2e_20_shot_chinese_mv_workflow(client):
    """T502: 20-shot Chinese MV full workflow: project -> script -> LLM job -> edit/reorder -> model compile -> export -> import roundtrip."""
    lyrics = "\n".join([
        "夜风穿过旧城街巷", "霓虹在雨后地面碎成星河", "女孩推开天台的铁门", "远处传来熟悉的旋律",
        "她闭上眼听见心跳", "回忆像潮水漫过脚踝", "那年夏天我们交换秘密", "纸飞机飞向湛蓝的晴空",
        "列车穿越无边的麦田", "光影在她侧脸上游走", "城市天际线缓缓亮起", "第一缕晨光刺破云层",
        "她在人海中回头寻找", "目光穿过匆匆的人群", "指尖触碰到微凉的空气", "时间仿佛停在这一秒",
        "把所有遗憾折成纸船", "放进奔向大海的河流", "抬头看见漫天烟火绽放", "我们终会抵达约定的星空",
    ])
    p = client.post("/api/v1/projects", json={"name": "星河之旅 MV", "project_type": "music_video", "aspect_ratio": "16:9", "target_duration_ms": 100000}).json()
    pid = p["id"]
    assert client.post(f"/api/v1/projects/{pid}/scripts", json={"input_type": "lyrics", "content": lyrics}).status_code == 201

    rj = client.post(f"/api/v1/projects/{pid}/storyboard-jobs", json={"target_shot_count": 20, "preserve_existing": False})
    job = client.get(f"/api/v1/jobs/{rj.json()['job_id']}").json()
    assert job["status"] == "succeeded" and job["result"]["applied_shot_count"] == 20

    shots = client.get(f"/api/v1/projects/{pid}/shots").json()
    assert len(shots) == 20 and [s["order_index"] for s in shots] == list(range(20))

    # Edit shot #5 & #12 (optimistic lock + revision snapshot)
    s5 = client.patch(f"/api/v1/shots/{shots[4]['id']}", json={"expected_version": shots[4]["version"], "changes": {"action": "特写：女孩眼角泛起泪光", "duration_ms": 6000}})
    assert s5.status_code == 200
    s12 = client.patch(f"/api/v1/shots/{shots[11]['id']}", json={"expected_version": shots[11]["version"], "changes": {"shot_size": "extreme_wide"}})
    assert s12.status_code == 200

    # Reorder (swap first two)
    rev = client.get(f"/api/v1/projects/{pid}").json()["revision"]
    ids = [s["id"] for s in shots]
    ids[0], ids[1] = ids[1], ids[0]
    ro = client.put(f"/api/v1/projects/{pid}/shots/order", json={"shot_ids": ids, "expected_project_revision": rev})
    assert ro.status_code == 200 and ro.json()["shots"][0]["id"] == shots[1]["id"]

    # Select two models: verified adapter (Gemini Omni) + unverified model -> both produce traceable results
    models = client.get("/api/v1/model-versions").json()["items"]
    omni = next(m for m in models if m["model_key"] == "gemini-omni-1.2-flash")
    seedance = next(m for m in models if "seedance" in m["model_key"])
    comp = client.post("/api/v1/prompts/compile", json={"shot_ids": ids[:4], "model_version_ids": [omni["id"], seedance["id"]]})
    assert comp.status_code == 200
    items = comp.json()["items"]
    assert len(items) == 8
    assert any(i.get("adapter_used", "").startswith("google_gemini/gemini-omni-1.2-flash:") for i in items)
    assert any(i.get("adapter_used", "").startswith("volcengine_ark/doubao-seedance-2-0-260128:") for i in items)

    # Export JSON & CSV & MD
    bundle = client.get(f"/api/v1/projects/{pid}/export?format=json").json()
    assert len(bundle["shots"]) == 20 and bundle["schema_version"] == "1.0.0"
    assert len(client.get(f"/api/v1/projects/{pid}/export?format=csv").content) > 200

    # Round-trip import preserves all 20 shots and their key fields
    imp = client.post("/api/v1/projects/import", json=bundle).json()
    imported_shots = client.get(f"/api/v1/projects/{imp['project']['id']}/shots").json()
    assert len(imported_shots) == 20
    assert [s["action"] for s in imported_shots] == [s["action"] for s in bundle["shots"]]
    assert [s["duration_ms"] for s in imported_shots] == [s["duration_ms"] for s in bundle["shots"]]

    # Re-open project fresh -> data persisted
    reopened = client.get(f"/api/v1/projects/{pid}").json()
    assert reopened["name"] == "星河之旅 MV"


def test_openai_compatible_provider_network_error_redacts_key(monkeypatch):
    secret = "sk-super-secret-key-123456"
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: (_ for _ in ()).throw(Exception(f"connection failed for key {secret}")))
    prov = OpenAICompatibleProvider("https://example.invalid/v1", secret, "test-model")
    try:
        prov.complete("sys", "user")
    except Exception as e:
        assert secret not in str(e)
