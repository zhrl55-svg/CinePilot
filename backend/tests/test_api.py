"""Contract tests aligned with docs/API_SPEC.md §5."""


def make_project(client, name="星空之约 MV", target_ms=30000, ratio="16:9"):
    r = client.post("/api/v1/projects", json={"name": name, "target_duration_ms": target_ms, "aspect_ratio": ratio})
    assert r.status_code == 201, r.text
    return r.json()


def make_shot(client, pid, action="抬头望向天空", start=0, dur=5000, order=0, **extra):
    body = {"order_index": order, "start_ms": start, "duration_ms": dur, "action": action, **extra}
    r = client.post(f"/api/v1/projects/{pid}/shots", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_health_and_request_id(client):
    r = client.get("/api/v1/health", headers={"X-Request-ID": "req-test-1"})
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert r.headers["X-Request-ID"] == "req-test-1"


def test_project_crud_and_error_envelope(client):
    p = make_project(client)
    pid = p["id"]
    assert client.get(f"/api/v1/projects/{pid}").status_code == 200
    upd = client.patch(f"/api/v1/projects/{pid}", json={"name": "改名后的 MV", "aspect_ratio": "9:16"})
    assert upd.status_code == 200 and upd.json()["name"] == "改名后的 MV" and upd.json()["aspect_ratio"] == "9:16"

    r404 = client.get("/api/v1/projects/nonexistent-id")
    assert r404.status_code == 404
    err = r404.json()["error"]
    assert err["code"] == "PROJECT_NOT_FOUND" and err["request_id"] and "message" in err and "details" in err

    r422 = client.post("/api/v1/projects", json={"name": "", "aspect_ratio": "21:9"})
    assert r422.status_code == 422
    assert r422.json()["error"]["code"] == "VALIDATION_ERROR"
    assert r422.json()["error"]["request_id"]

    assert client.delete(f"/api/v1/projects/{pid}").status_code == 204
    assert client.get(f"/api/v1/projects/{pid}").status_code == 404


def test_delete_project_cleans_child_rows(client, db_session_factory):
    from sqlalchemy import func, select

    from app.db.models import Character, Scene, ScriptRevision, Shot
    p = make_project(client)
    pid = p["id"]
    client.post(f"/api/v1/projects/{pid}/scripts", json={"content": "夜晚的城市"})
    ch = client.post(f"/api/v1/projects/{pid}/characters", json={"name": "女主"}).json()
    sc = client.post(f"/api/v1/projects/{pid}/scenes", json={"name": "山顶"}).json()
    make_shot(client, pid, scene_id=sc["id"], character_ids=[ch["id"]])
    assert client.delete(f"/api/v1/projects/{pid}").status_code == 204

    with db_session_factory() as db:
        assert db.scalar(select(func.count(ScriptRevision.id))) == 0
        assert db.scalar(select(func.count(Character.id))) == 0
        assert db.scalar(select(func.count(Scene.id))) == 0
        assert db.scalar(select(func.count(Shot.id))) == 0


def test_script_revisions(client):
    p = make_project(client)
    pid = p["id"]
    assert client.get(f"/api/v1/projects/{pid}/scripts/latest").status_code == 404
    r1 = client.post(f"/api/v1/projects/{pid}/scripts", json={"input_type": "lyrics", "content": "第一段歌词"})
    r2 = client.post(f"/api/v1/projects/{pid}/scripts", json={"input_type": "lyrics", "content": "第二段歌词"})
    assert r1.json()["revision_no"] == 1 and r2.json()["revision_no"] == 2
    latest = client.get(f"/api/v1/projects/{pid}/scripts/latest").json()
    assert latest["content"] == "第二段歌词"
    # Oversized script >100KB rejected with 422
    r_big = client.post(f"/api/v1/projects/{pid}/scripts", json={"content": "字" * 100001})
    assert r_big.status_code == 422 and r_big.json()["error"]["request_id"]


def test_shot_crud_optimistic_lock_and_refs(client):
    p1 = make_project(client, "项目A")
    p2 = make_project(client, "项目B")
    ch2 = client.post(f"/api/v1/projects/{p2['id']}/characters", json={"name": "乙项目角色"}).json()

    s = make_shot(client, p1["id"], "女主走进雨夜", dur=5000)
    upd = client.patch(f"/api/v1/shots/{s['id']}", json={"expected_version": 1, "changes": {"duration_ms": 6000}})
    assert upd.status_code == 200 and upd.json()["version"] == 2 and upd.json()["duration_ms"] == 6000

    conflict = client.patch(f"/api/v1/shots/{s['id']}", json={"expected_version": 1, "changes": {"duration_ms": 7000}})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "SHOT_VERSION_CONFLICT"
    assert conflict.json()["error"]["details"]["current_version"] == 2
    # Original not overwritten after conflict
    assert client.get(f"/api/v1/projects/{p1['id']}/shots").json()[0]["duration_ms"] == 6000

    # Cross-project character reference rejected
    cross = client.patch(f"/api/v1/shots/{s['id']}", json={"expected_version": 2, "changes": {"character_ids": [ch2["id"]]}})
    assert cross.status_code == 400 and cross.json()["error"]["code"] == "CROSS_PROJECT_REFERENCE"

    # Null action rejected cleanly (not silent overwrite with null)
    null_action = client.patch(f"/api/v1/shots/{s['id']}", json={"expected_version": 2, "changes": {"action": None}})
    assert null_action.status_code == 422

    assert client.delete(f"/api/v1/shots/{s['id']}").status_code == 204
    assert client.get(f"/api/v1/projects/{p1['id']}/shots").json() == []


def test_shot_reorder_and_atomicity(client):
    p1 = make_project(client)
    p2 = make_project(client, "其他项目")
    a = make_shot(client, p1["id"], "镜头A", order=0)
    b = make_shot(client, p1["id"], "镜头B", order=1)
    c = make_shot(client, p1["id"], "镜头C", order=2)
    other = make_shot(client, p2["id"], "外部镜头", order=0)
    rev = client.get(f"/api/v1/projects/{p1['id']}").json()["revision"]

    # Duplicate IDs rejected
    r_dup = client.put(f"/api/v1/projects/{p1['id']}/shots/order", json={"shot_ids": [a["id"], a["id"], b["id"]], "expected_project_revision": rev})
    assert r_dup.status_code == 422 and r_dup.json()["error"]["code"] == "INVALID_SHOT_ORDER"

    # Cross-project ID rejected
    r_cross = client.put(f"/api/v1/projects/{p1['id']}/shots/order", json={"shot_ids": [a["id"], b["id"], other["id"]], "expected_project_revision": rev})
    assert r_cross.status_code == 422

    # Partial list rejected
    r_part = client.put(f"/api/v1/projects/{p1['id']}/shots/order", json={"shot_ids": [a["id"], b["id"]], "expected_project_revision": rev})
    assert r_part.status_code == 422

    # Valid reorder
    ok = client.put(f"/api/v1/projects/{p1['id']}/shots/order", json={"shot_ids": [c["id"], a["id"], b["id"]], "expected_project_revision": rev})
    assert ok.status_code == 200
    body = ok.json()
    assert body["project_revision"] == rev + 1
    assert [s["id"] for s in body["shots"]] == [c["id"], a["id"], b["id"]]
    assert [s["order_index"] for s in body["shots"]] == [0, 1, 2]
    assert [s["start_ms"] for s in body["shots"]] == [0, 5000, 10000]
    assert body["timeline_issues"] == []

    # Stale revision -> 409
    stale = client.put(f"/api/v1/projects/{p1['id']}/shots/order", json={"shot_ids": [a["id"], b["id"], c["id"]], "expected_project_revision": rev})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "PROJECT_REVISION_CONFLICT"

    # recalculate_timeline=False keeps original start_ms and reports overlap warning without error overwrite
    rev2 = body["project_revision"]
    keep = client.put(f"/api/v1/projects/{p1['id']}/shots/order", json={"shot_ids": [b["id"], c["id"], a["id"]], "expected_project_revision": rev2, "recalculate_timeline": False})
    assert keep.status_code == 200
    assert [s["start_ms"] for s in keep.json()["shots"]] == [10000, 0, 5000]


def test_characters_scenes_lock_and_delete_guard(client):
    p = make_project(client)
    pid = p["id"]
    r_ch = client.post(f"/api/v1/projects/{pid}/characters", json={
        "name": "女主", "description": "主角", "wardrobe": {"top": "white shirt"},
        "appearance": {"hair": "black long hair"}, "locked_fields": ["wardrobe.top", "appearance.hair"],
    })
    assert r_ch.status_code == 201, r_ch.text
    ch = r_ch.json()

    bad_lock = client.post(f"/api/v1/projects/{pid}/characters", json={"name": "坏字段", "locked_fields": ["hacker_field.x"]})
    assert bad_lock.status_code == 422 and bad_lock.json()["error"]["code"] == "INVALID_LOCKED_FIELD"

    # Locked field modification without force -> 409
    no_force = client.patch(f"/api/v1/characters/{ch['id']}", json={"wardrobe": {"top": "red dress"}})
    assert no_force.status_code == 409 and no_force.json()["error"]["code"] == "LOCKED_FIELD_CONFLICT"

    with_force = client.patch(f"/api/v1/characters/{ch['id']}", json={"wardrobe": {"top": "red dress"}, "force": True})
    assert with_force.status_code == 200 and with_force.json()["wardrobe"]["top"] == "red dress"

    sc = client.post(f"/api/v1/projects/{pid}/scenes", json={
        "name": "山顶星空", "location": "山顶", "environment": {"weather": "clear"},
        "lighting": {"style": "moonlit"}, "locked_fields": ["lighting.style"],
    }).json()

    make_shot(client, pid, "女主穿着红色连衣裙站在正午阳光里", scene_id=sc["id"], character_ids=[ch["id"]])

    # Delete referenced character/scene without force -> 409 warning
    del_ch = client.delete(f"/api/v1/characters/{ch['id']}")
    assert del_ch.status_code == 409 and del_ch.json()["error"]["code"] == "CHARACTER_IN_USE"
    del_sc = client.delete(f"/api/v1/scenes/{sc['id']}")
    assert del_sc.status_code == 409 and del_sc.json()["error"]["code"] == "SCENE_IN_USE"

    # Consistency check produces readable warning on locked scene lighting vs "正午阳光"
    report = client.post(f"/api/v1/projects/{pid}/consistency/check", json={}).json()
    assert report["shot_count"] == 1
    codes = [i["code"] for i in report["results"][0]["issues"]]
    assert "LOCKED_SCENE_CONFLICT" in codes

    # Force delete unlinks cleanly
    assert client.delete(f"/api/v1/characters/{ch['id']}?force=true").status_code == 204
    assert client.delete(f"/api/v1/scenes/{sc['id']}?force=true").status_code == 204
    updated = client.get(f"/api/v1/projects/{pid}/shots").json()[0]
    assert updated["character_ids"] == [] and updated["scene_id"] is None


def test_consistency_wardrobe_conflict(client):
    p = make_project(client)
    pid = p["id"]
    ch = client.post(f"/api/v1/projects/{pid}/characters", json={
        "name": "女主", "wardrobe": {"top": "white shirt"}, "locked_fields": ["wardrobe.top"],
    }).json()
    make_shot(client, pid, "女主换上black dress走进会场", character_ids=[ch["id"]])
    report = client.post(f"/api/v1/projects/{pid}/consistency/check", json={}).json()
    issues = report["results"][0]["issues"]
    assert any(i["code"] == "LOCKED_WARDROBE_CONFLICT" for i in issues)


def test_model_registry_compatibility_and_compile_snapshots(client):
    r = client.get("/api/v1/model-versions")
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) >= 2
    # Both fictional test models and officially verified real model versions are seeded
    fictional = [m for m in items if m["is_fictional_test_model"]]
    assert len(fictional) >= 2 and all(m["provider"] == "example_provider" for m in fictional)
    beta = next(m for m in items if "beta" in m["model_key"])
    alpha = next(m for m in items if "alpha" in m["model_key"])
    assert beta["capabilities"]["text_to_video"] is None
    assert beta["constraints"]["durations_ms"] is None

    p = make_project(client, ratio="16:9")
    s = make_shot(client, p["id"], "人物站在山顶抬头看向银河", dur=6000, shot_size="wide", camera_motion="dolly_in")

    # Compatibility check: unknown duration -> warning CAPABILITY_UNKNOWN, never guessed as supported/unsupported
    comp = client.post("/api/v1/compatibility/check", json={"shot_ids": [s["id"]], "model_version_ids": [beta["id"], alpha["id"]]})
    assert comp.status_code == 200, comp.text
    by_model = {c["model_version_id"]: c for c in comp.json()["results"]}
    beta_codes = [i["code"] for i in by_model[beta["id"]]["issues"]]
    assert "CAPABILITY_UNKNOWN" in beta_codes
    assert all(i["severity"] != "error" for i in by_model[beta["id"]]["issues"])
    alpha_codes = [i["code"] for i in by_model[alpha["id"]]["issues"]]
    assert "DURATION_NOT_IN_SUPPORTED_LIST" in alpha_codes
    # Supported duration 5000 does not trigger duration warning
    s_supported = make_shot(client, p["id"], "支持档位镜头", dur=5000, order=1)
    comp_ok = client.post("/api/v1/compatibility/check", json={"shot_ids": [s_supported["id"]], "model_version_ids": [alpha["id"]]}).json()
    assert "DURATION_NOT_IN_SUPPORTED_LIST" not in [i["code"] for i in comp_ok["results"][0]["issues"]]

    # Compile prompts for two models -> different snapshots, warnings present, persisted immutably
    c1 = client.post("/api/v1/prompts/compile", json={"shot_ids": [s["id"]], "model_version_ids": [alpha["id"], beta["id"]]})
    assert c1.status_code == 200, c1.text
    c1_items = c1.json()["items"]
    assert len(c1_items) == 2
    assert all(i["warnings"] for i in c1_items)
    assert c1_items[0]["verification_status"] != "verified"

    # Original shot untouched by compilation
    after_shot = next(x for x in client.get(f"/api/v1/projects/{p['id']}/shots").json() if x["id"] == s["id"])
    assert after_shot["duration_ms"] == 6000 and after_shot["version"] == s["version"]

    # Modify shot and recompile -> new snapshot rows, historical records retained
    client.patch(f"/api/v1/shots/{s['id']}", json={"expected_version": after_shot["version"], "changes": {"action": "人物转身走向远方"}})
    client.post("/api/v1/prompts/compile", json={"shot_ids": [s["id"]], "model_version_ids": [beta["id"]]})
    history = client.get(f"/api/v1/projects/{p['id']}/compiled-prompts").json()
    assert len(history) == 3
    assert any("看向银河" in h["positive_prompt"] for h in history)
    assert any("转身走向远方" in h["positive_prompt"] for h in history)


def test_export_formats_csv_injection_and_json_roundtrip(client):
    p = make_project(client, name="导出测试 MV")
    pid = p["id"]
    client.post(f"/api/v1/projects/{pid}/scripts", json={"input_type": "lyrics", "content": "歌词内容"})
    ch = client.post(f"/api/v1/projects/{pid}/characters", json={"name": "女主", "wardrobe": {"top": "white"}}).json()
    sc = client.post(f"/api/v1/projects/{pid}/scenes", json={"name": "雨夜街头"}).json()
    make_shot(client, pid, action="=SUM(A1:A10) 危险公式开头文本", scene_id=sc["id"], character_ids=[ch["id"]], dur=5000)
    models = client.get("/api/v1/model-versions").json()["items"]
    s_id = client.get(f"/api/v1/projects/{pid}/shots").json()[0]["id"]
    client.post("/api/v1/prompts/compile", json={"shot_ids": [s_id], "model_version_ids": [models[0]["id"]]})

    rj = client.get(f"/api/v1/projects/{pid}/export?format=json")
    assert rj.status_code == 200 and "attachment" in rj.headers["content-disposition"]
    bundle = rj.json()
    assert bundle["schema_version"] == "1.0.0"
    assert len(bundle["shots"]) == 1 and len(bundle["characters"]) == 1 and len(bundle["compiled_prompts"]) == 1

    rc = client.get(f"/api/v1/projects/{pid}/export?format=csv")
    assert rc.status_code == 200
    assert rc.content.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM
    csv_text = rc.content.decode("utf-8-sig")
    assert "'=SUM(A1:A10)" in csv_text

    rm = client.get(f"/api/v1/projects/{pid}/export?format=md")
    assert rm.status_code == 200 and "验证状态" in rm.text and "制作包" in rm.text

    # Round-trip JSON import creates a new project without overwriting the source project
    before_count = len(client.get("/api/v1/projects").json())
    imp = client.post("/api/v1/projects/import", json=bundle)
    assert imp.status_code == 201, imp.text
    new_pid = imp.json()["project"]["id"]
    assert new_pid != pid
    assert len(client.get("/api/v1/projects").json()) == before_count + 1

    new_shots = client.get(f"/api/v1/projects/{new_pid}/shots").json()
    old_shots = client.get(f"/api/v1/projects/{pid}/shots").json()
    assert len(new_shots) == len(old_shots) == 1
    assert new_shots[0]["action"] == old_shots[0]["action"]
    assert new_shots[0]["duration_ms"] == old_shots[0]["duration_ms"]
    assert len(new_shots[0]["character_ids"]) == 1 and new_shots[0]["scene_id"] is not None

    # Bad schema version rejected
    bad = client.post("/api/v1/projects/import", json={"schema_version": "99.0.0", "project": {"name": "x"}})
    assert bad.status_code == 422
