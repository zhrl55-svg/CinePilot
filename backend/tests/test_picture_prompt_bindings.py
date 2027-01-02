import json

import pytest

from app.services.shot_visual_prompt import _with_picture_references

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64


def test_visual_generation_uses_asset_names_and_picture_order_without_vision(client, monkeypatch, tmp_path):
    import app.api.asset_image_routes as assets
    import app.services.shot_visual_prompt as visual
    import app.services.image_vision as vision

    monkeypatch.setattr(assets, "ASSET_IMAGE_ROOT", tmp_path / "assets")
    monkeypatch.setattr(vision, "ensure_refs_described", lambda *a, **k: pytest.fail("不应识别图片"))
    pid = client.post("/api/v1/projects", json={"name": "编号测试"}).json()["id"]
    char = client.post(f"/api/v1/projects/{pid}/characters", json={"name": "林秀兰"}).json()["id"]
    scene = client.post(f"/api/v1/projects/{pid}/scenes", json={"name": "大厅"}).json()["id"]
    shot = client.post(f"/api/v1/projects/{pid}/shots", json={
        "order_index": 0, "start_ms": 0, "duration_ms": 5000, "action": "林秀兰走近大厅",
        "character_ids": [char], "scene_id": scene,
    }).json()
    for kind, aid in (("scene", scene), ("character", char)):
        r = client.post(f"/api/v1/assets/{kind}/{aid}/images", files={"image": ("ref.png", PNG, "image/png")})
        assert r.status_code == 201
    captured = {}

    class Provider:
        def complete_text(self, system, user, **kwargs):
            captured.update(json.loads(user))
            return "<Picture 2> moves forward slowly as the camera tracks toward the subject."

    monkeypatch.setattr(visual, "get_effective_llm_settings", lambda: {"provider": "openai_compatible", "base_url": "test"})
    monkeypatch.setattr(visual, "get_llm_provider", lambda *_: Provider())
    r = client.post(f"/api/v1/shots/{shot['id']}/generate-visual-prompt", json={"expected_version": shot["version"]})
    assert r.status_code == 200, r.text
    assert [(i["picture"], i["asset_type"], i["asset_name"]) for i in captured["images"]] == [
        ("<Picture 1>", "scene", "大厅"), ("<Picture 2>", "character", "林秀兰"),
    ]
    assert all("description" not in i for i in captured["images"])
    assert "<Picture 1>" in r.json()["director_notes"] and "<Picture 2>" in r.json()["director_notes"]


def test_nonexistent_picture_number_is_rejected():
    with pytest.raises(ValueError, match="不存在"):
        _with_picture_references("The subject in <Picture 2> moves.", [{"role": "reference", "asset_type": None}])
