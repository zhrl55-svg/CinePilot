from pathlib import Path

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def _shot(client, name="参考图测试"):
    pid = client.post("/api/v1/projects", json={"name": name, "aspect_ratio": "16:9"}).json()["id"]
    s = client.post(f"/api/v1/projects/{pid}/shots", json={"order_index": 0, "start_ms": 0, "duration_ms": 3000, "action": "女孩在雨中撑伞旋转", "director_notes": "A girl spins slowly under an umbrella in the rain."}).json()
    return pid, s


def _upload(client, shot_id, data=PNG, name="a.png", role="reference", ctype="image/png"):
    return client.post(f"/api/v1/shots/{shot_id}/reference-images?filename={name}&role={role}", content=data, headers={"Content-Type": ctype})


def test_upload_list_reorder_role_and_delete(client, tmp_path):
    pid, s = _shot(client)
    a = _upload(client, s["id"], PNG, "a.png").json()
    b = _upload(client, s["id"], JPG, "b.jpg", ctype="image/jpeg").json()
    c = _upload(client, s["id"], PNG, "c.png", role="first_frame").json()
    assert a["mime_type"] == "image/png" and b["mime_type"] == "image/jpeg" and c["role"] == "first_frame"
    items = client.get(f"/api/v1/shots/{s['id']}/reference-images").json()["items"]
    assert [i["original_name"] for i in items] == ["a.png", "b.jpg", "c.png"]
    assert client.get(f"/api/v1/projects/{pid}/reference-images").json()["items"][0]["shot_id"] == s["id"]

    # file served with stored bytes
    f = client.get(a["file_url"])
    assert f.status_code == 200 and f.content == PNG and f.headers["content-type"] == "image/png"

    # only one first frame per shot
    r = client.patch(f"/api/v1/reference-images/{a['id']}", json={"role": "first_frame"}).json()
    roles = {i["original_name"]: i["role"] for i in r["items"]}
    assert roles == {"a.png": "first_frame", "b.jpg": "reference", "c.png": "reference"}

    # reorder: move c to front
    r = client.patch(f"/api/v1/reference-images/{c['id']}", json={"order_index": 0}).json()
    assert [i["original_name"] for i in r["items"]] == ["c.png", "a.png", "b.jpg"]

    # delete removes row and file
    stored = Path(tmp_path / "shot_refs" / pid / s["id"])
    assert len(list(stored.iterdir())) == 3
    assert client.delete(f"/api/v1/reference-images/{b['id']}").status_code == 204
    assert len(list(stored.iterdir())) == 2
    assert [i["order_index"] for i in client.get(f"/api/v1/shots/{s['id']}/reference-images").json()["items"]] == [0, 1]


def test_rejects_non_images_and_enforces_limit(client):
    _, s = _shot(client)
    bad = _upload(client, s["id"], b"hello world, not an image", "x.txt", ctype="text/plain")
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "REF_IMAGE_UNSUPPORTED"
    for i in range(9):
        assert _upload(client, s["id"], PNG, f"{i}.png").status_code == 201
    over = _upload(client, s["id"], PNG, "10.png")
    assert over.status_code == 409 and over.json()["error"]["code"] == "REF_IMAGE_LIMIT"


def test_large_upload_allowed_past_json_body_cap(client):
    _, s = _shot(client)
    big = PNG + b"\x00" * (3 * 1024 * 1024)  # > default 2MB JSON body cap
    assert _upload(client, s["id"], big, "big.png").status_code == 201


def test_import_local_and_shot_delete_cleans_files(client, tmp_path):
    pid, s = _shot(client)
    src = tmp_path / "local_ref.webp"
    src.write_bytes(b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 32)
    r = client.post(f"/api/v1/shots/{s['id']}/reference-images/import-local", json={"file_path": str(src)})
    assert r.status_code == 201 and r.json()["mime_type"] == "image/webp"
    missing = client.post(f"/api/v1/shots/{s['id']}/reference-images/import-local", json={"file_path": str(tmp_path / 'nope.png')})
    assert missing.status_code == 422
    folder = tmp_path / "shot_refs" / pid / s["id"]
    assert folder.is_dir()
    assert client.delete(f"/api/v1/shots/{s['id']}").status_code == 204
    assert not folder.exists()
    assert client.get(f"/api/v1/projects/{pid}/reference-images").json()["items"] == []


def test_tela_ref2va_uses_shot_reference_images(client):
    from app.db.models import Shot
    from app.services.tela import build_request

    _, s = _shot(client)
    for i in range(4):
        _upload(client, s["id"], PNG, f"r{i}.png")
    import app.main as main_mod
    with main_mod.SessionLocal() as db:
        shot = db.get(Shot, s["id"])
        req = build_request(db, shot, {})  # no mode given -> shot refs make it ref2va
        assert req["mode"] == "ref2va" and req["refs_source"] == "shot" and len(req["refs"]) == 3
        assert all(r.endswith(":0.92mp") for r in req["refs"])
        assert any("最多使用前 3 张" in w for w in req["warnings"])
        t2v = build_request(db, shot, {"mode": "t2va"})
        assert t2v["refs"] == [] and any("不会使用" in w for w in t2v["warnings"])


def test_comfyui_auto_input_image_prefers_first_frame(client):
    from types import SimpleNamespace

    from app.db.models import Shot
    from app.services.comfyui import pick_auto_input_image

    _, s = _shot(client)
    _upload(client, s["id"], PNG, "ref.png")
    _upload(client, s["id"], PNG, "first.png", role="first_frame")
    import app.main as main_mod
    with main_mod.SessionLocal() as db:
        shot = db.get(Shot, s["id"])
        with_slot = SimpleNamespace(slot_mapping={"input_image": {"node": "5", "input": "image"}})
        assert pick_auto_input_image(db, with_slot, shot, {}).original_name == "first.png"
        assert pick_auto_input_image(db, with_slot, shot, {"input_image": "manual.png"}) is None
        assert pick_auto_input_image(db, SimpleNamespace(slot_mapping={}), shot, {}) is None


def test_compile_lists_reference_images_and_seedance_first_last(client):
    _, s = _shot(client)
    _upload(client, s["id"], PNG, "start.png", role="first_frame")
    _upload(client, s["id"], PNG, "end.png", role="last_frame")
    models = {m["model_key"]: m for m in client.get("/api/v1/model-versions").json()["items"]}
    item = client.post("/api/v1/prompts/compile", json={"shot_ids": [s["id"]], "model_version_ids": [models["doubao-seedance-2-0-260128"]["id"]]}).json()["items"][0]
    refs = [a for a in item["required_assets"] if a["type"] == "shot_reference_image"]
    assert [a["role"] for a in refs] == ["first_frame", "last_frame"]
    content = item["suggested_parameters"]["content"]
    assert [c.get("role") for c in content[1:]] == ["first_frame", "last_frame"]
    assert "start.png" in content[1]["image_url"]["url"]


def test_tela_last_frame_auto_mode_uses_fl2va_and_sends_last_frame(client):
    from app.db.models import Shot
    from app.services.tela import build_request, preflight

    _, s = _shot(client)
    _upload(client, s["id"], PNG, "end.png", role="last_frame")
    import app.main as main_mod
    with main_mod.SessionLocal() as db:
        shot = db.get(Shot, s["id"])
        req = build_request(db, shot, {})  # default auto mode
        assert req["mode"] == "fl2va"
        assert req["body"]["last_frame"].endswith(".png") and "/shot_refs/" in req["body"]["last_frame"]
        assert "refs" not in req["body"] and req["body"]["model"] == "minimax-h3-fl2va-int4.safetensors"
        pf = preflight(db, shot, {}, base_url="http://127.0.0.1:59997")
        assert pf["mode"] == "fl2va" and pf["request_preview"].get("last_frame")
        # Explicit t2va never receives keyframes, and warns prominently
        t2v = build_request(db, shot, {"mode": "t2va"})
        assert "last_frame" not in t2v["body"] and any("不会使用" in w for w in t2v["warnings"])


def test_prompt_translate_endpoint_offline(client):
    r = client.post("/api/v1/prompts/translate", json={"text": "清晨金色的阳光越过草原尽头，一条银色河流蜿蜒。"})
    assert r.status_code == 200
    body = r.json()
    assert body["used_llm"] is False and "grassland" in body["english"].lower()


def test_move_reference_images_between_shots(client):

    def png_bytes():
        # Minimal valid PNG signature + IHDR chunk + IEND (sniff_image_mime only checks signature)
        return b"\x89PNG\r\n\x1a\n" + b"\x00" * 32

    p = client.post("/api/v1/projects", json={"name": "参考图移动测试", "aspect_ratio": "16:9"}).json()
    s1 = client.post(f"/api/v1/projects/{p['id']}/shots", json={"order_index": 0, "start_ms": 0, "duration_ms": 3000, "action": "第一镜"}).json()
    s2 = client.post(f"/api/v1/projects/{p['id']}/shots", json={"order_index": 1, "start_ms": 3000, "duration_ms": 3000, "action": "第二镜"}).json()
    r1 = client.post(f"/api/v1/shots/{s1['id']}/reference-images?filename=a.png&role=first_frame", content=png_bytes(), headers={"Content-Type": "image/png"})
    r2 = client.post(f"/api/v1/shots/{s1['id']}/reference-images?filename=b.png&role=reference", content=png_bytes(), headers={"Content-Type": "image/png"})
    assert r1.status_code == 201 and r2.status_code == 201
    id1, id2 = r1.json()["id"], r2.json()["id"]
    # Move both to s2
    mv = client.post(f"/api/v1/shots/{s1['id']}/reference-images/move", json={"ref_ids": [id1, id2], "target_shot_id": s2["id"], "mode": "move"})
    assert mv.status_code == 200, mv.text
    body = mv.json()
    assert len(body["items"]) == 0 and len(body["target_items"]) == 2
    # Check files exist on disk for target items
    for t in body["target_items"]:
        f = client.get(f"/api/v1/reference-images/{t['id']}/file")
        assert f.status_code == 200
    # Same-shot move is a no-op list return or rejects; cross-project must fail
    p2 = client.post("/api/v1/projects", json={"name": "另一个项目"}).json()
    s3 = client.post(f"/api/v1/projects/{p2['id']}/shots", json={"order_index": 0, "start_ms": 0, "duration_ms": 3000, "action": "别的项目镜头"}).json()
    cross = client.post(f"/api/v1/shots/{s2['id']}/reference-images/move", json={"ref_ids": [id1], "target_shot_id": s3["id"]})
    assert cross.status_code == 422
