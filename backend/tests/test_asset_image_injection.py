import pytest

from app.db.models import AssetImage, AssetImageGenerationJob

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64


@pytest.mark.parametrize("kind", ["character", "scene", "prop"])
def test_local_import_injects_existing_and_future_linked_shots(client, tmp_path, monkeypatch, kind):
    import app.api.asset_image_routes as routes
    monkeypatch.setattr(routes, "ASSET_IMAGE_ROOT", tmp_path / "assets")
    pid = client.post("/api/v1/projects", json={"name": "自动注入测试"}).json()["id"]
    asset = client.post(f"/api/v1/projects/{pid}/{kind}s", json={"name": "测试资产"}).json()
    link = {"character_ids": [asset["id"]]} if kind == "character" else (
        {"scene_id": asset["id"]} if kind == "scene" else {"prop_ids": [asset["id"]]}
    )

    def make_shot(index):
        r = client.post(f"/api/v1/projects/{pid}/shots", json={
            "order_index": index, "start_ms": index * 3000, "duration_ms": 3000,
            "action": "测试动作", **link,
        })
        assert r.status_code == 201, r.text
        return r.json()["id"]

    first = make_shot(0)
    r = client.post(f"/api/v1/assets/{kind}/{asset['id']}/images",
                    files={"image": ("local.png", PNG, "image/png")})
    assert r.status_code == 201, r.text
    image = r.json()
    assert image["source"] == "local" and image["is_confirmed"]
    assert image["injected_shots"] == 1
    second = make_shot(1)
    for sid in (first, second):
        refs = client.get(f"/api/v1/shots/{sid}/reference-images").json()["items"]
        assert len(refs) == 1 and image["id"] in refs[0]["note"]
    again = client.post(f"/api/v1/asset-images/{image['id']}/confirm").json()
    assert again["injected_shots"] == 0 and again["already_present"] == 2


def test_comfyui_candidate_waits_for_confirmation(client, db_session_factory, tmp_path):
    pid = client.post("/api/v1/projects", json={"name": "候选图测试"}).json()["id"]
    asset = client.post(f"/api/v1/projects/{pid}/characters", json={"name": "角色"}).json()
    shot = client.post(f"/api/v1/projects/{pid}/shots", json={
        "order_index": 0, "start_ms": 0, "duration_ms": 3000, "action": "站立", "character_ids": [asset["id"]],
    }).json()
    path = tmp_path / "generated.png"
    path.write_bytes(PNG)
    with db_session_factory() as db:
        image = AssetImage(project_id=pid, asset_type="character", asset_id=asset["id"],
                           stored_path=str(path), original_name="generated.png", size_bytes=len(PNG))
        db.add(image)
        db.flush()
        iid = image.id
        db.add(AssetImageGenerationJob(project_id=pid, asset_type="character", asset_id=asset["id"],
                                      prompt="test", result_image_id=iid, status="succeeded"))
        db.commit()
    listed = client.get(f"/api/v1/assets/character/{asset['id']}/images").json()["items"]
    assert listed[0]["source"] == "comfyui" and not listed[0]["is_confirmed"]
    assert client.get(f"/api/v1/shots/{shot['id']}/reference-images").json()["items"] == []
    assert client.post(f"/api/v1/asset-images/{iid}/confirm").json()["injected_shots"] == 1
