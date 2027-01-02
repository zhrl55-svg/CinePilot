import json

import pytest

from app.services.h3_prompt import build_h3_prompt


@pytest.mark.parametrize("mode,first,last", [
    ("ref2va", False, False), ("fl2va", True, True),
    ("fl2va", True, False), ("fl2va", False, True),
])
def test_h3_image_modes_keep_motion_and_omit_static_descriptions(mode, first, last):
    text = build_h3_prompt(
        visual_en="She grips the handle, her brows tightening.",
        characters_en=["scarlet silk coat"], scene_en="marble atrium",
        refs_vision=[{"role": "reference", "description_en": "scarlet silk coat in a marble atrium"}],
        first_frame_en="scarlet silk coat", last_frame_en="marble atrium",
        mode=mode, has_first=first, has_last=last, camera_motion="dolly_in",
    )
    assert "grips the handle" in text and "camera pushes in" in text
    assert "scarlet silk coat" not in text and "marble atrium" not in text


def test_keyframe_preserves_timed_camera_direction():
    text = build_h3_prompt(visual_en="The camera tracks her hand, then tilts up to her eyes.",
                           mode="fl2va", has_first=True, camera_motion="static")
    assert "tracks her hand, then tilts up" in text
    assert "locked-off static camera" not in text


def test_offline_motion_fallback_omits_static_appearance():
    from app.services.shot_visual_prompt import _offline_motion
    text = _offline_motion("穿红色长裙的女孩皱眉，握紧门把手，随后抬头。")
    assert "brows knit" in text and "tightens their grip" in text and "raises their head" in text
    assert "red" not in text and "dress" not in text


def test_h3_text_mode_keeps_subject_and_setting():
    text = build_h3_prompt(visual_en="She opens the door.", characters_en=["scarlet silk coat"],
                           scene_en="marble atrium", mode="t2va")
    assert "scarlet silk coat" in text and "marble atrium" in text


def test_plain_and_tela_compilation_do_not_reinsert_asset_descriptions(client):
    pid = client.post("/api/v1/projects", json={"name": "编译测试"}).json()["id"]
    char = client.post(f"/api/v1/projects/{pid}/characters", json={
        "name": "女孩", "appearance": {"en": "scarlet silk coat"},
    }).json()
    scene = client.post(f"/api/v1/projects/{pid}/scenes", json={
        "name": "大厅", "environment": {"en": "marble atrium"},
    }).json()
    shot = client.post(f"/api/v1/projects/{pid}/shots", json={
        "order_index": 0, "start_ms": 0, "duration_ms": 5000, "action": "女孩握紧门把手",
        "character_ids": [char["id"]], "scene_id": scene["id"],
        "director_notes": "She grips the handle, her brows tightening as the camera moves closer.",
    }).json()
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    assert client.post(f"/api/v1/shots/{shot['id']}/reference-images?filename=ref.png&role=reference",
                       content=png, headers={"Content-Type": "image/png"}).status_code == 201
    for engine in ("tela&template=true", "tela&template=false", "comfy"):
        prompt = client.get(f"/api/v1/shots/{shot['id']}/compiled-prompt?engine={engine}").json()["prompt"]
        assert "grips the handle" in prompt
        assert "scarlet silk coat" not in prompt and "marble atrium" not in prompt


def test_generation_requests_motion_without_asset_designs(client, monkeypatch):
    import app.services.shot_visual_prompt as visual

    pid = client.post("/api/v1/projects", json={"name": "动作测试"}).json()["id"]
    shot = client.post(f"/api/v1/projects/{pid}/shots", json={
        "order_index": 0, "start_ms": 0, "duration_ms": 5000, "action": "女孩握紧门把手，皱眉",
    }).json()
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    assert client.post(f"/api/v1/shots/{shot['id']}/reference-images?filename=ref.png&role=first_frame",
                       content=png, headers={"Content-Type": "image/png"}).status_code == 201
    captured = {}

    class Provider:
        def complete_text(self, system, user, **kwargs):
            captured["system"] = system
            captured["data"] = json.loads(user)
            return "She grips the handle, her brows tightening as the camera slowly pushes in."

    monkeypatch.setattr(visual, "get_effective_llm_settings", lambda: {"provider": "openai_compatible", "base_url": "test"})
    monkeypatch.setattr(visual, "get_llm_provider", lambda *_: Provider())
    monkeypatch.setattr("app.services.image_vision.ensure_refs_described", lambda *a, **k: (0, ""))
    result = client.post(f"/api/v1/shots/{shot['id']}/generate-visual-prompt",
                         json={"expected_version": shot["version"]})
    assert result.status_code == 200
    assert captured["data"]["scene"] is None
    assert "禁止复述" in captured["system"]
    assert captured["data"]["mode"] == "fl2va"
