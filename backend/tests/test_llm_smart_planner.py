"""Tests for smarter LLM planner: cinematic system prompt, context bible, character binding, HTTP client compatibility."""
from __future__ import annotations

import io
import json
import urllib.error

from app.adapters.llm import MockLLMProvider, OpenAICompatibleProvider
from app.services.planner import SYSTEM_PROMPT, generate_storyboard_draft


def test_system_prompt_has_cinematic_grammar_rules():
    assert "正反打" in SYSTEM_PROMPT or "Shot / Reverse-Shot" in SYSTEM_PROMPT
    assert "180" in SYSTEM_PROMPT
    assert "visual_prompt" in SYSTEM_PROMPT
    assert "严禁在 visual_prompt" in SYSTEM_PROMPT


def test_dialogue_script_offline_planner_shot_reverse_shot():
    script = (
        "内景·深夜咖啡馆\n"
        "林晚推门走进店里，雨水顺着发梢滴落。\n"
        "林晚：“你迟到了整整一个小时。”\n"
        "陈默：“火车在半路抛锚了，我连夜赶过来的。”\n"
        "林晚：“这封信，你必须今晚亲自交给她。”\n"
        "陈默接过信，手指微微颤抖。\n"
    )
    prov = MockLLMProvider()
    draft = generate_storyboard_draft(prov, script, 7, max_retries=0)
    shots = draft["shots"]
    assert len(shots) == 7
    # Establishing wide shot first
    assert shots[0]["shot_size"] in ("wide", "extreme_wide")
    actions = " ".join(s["action"] for s in shots)
    assert "林晚" in actions and "陈默" in actions
    # Dialogue prompts must NOT contain the Chinese dialogue lines verbatim (video models can't speak text)
    for s in shots:
        if "台词：" in s["narrative_purpose"]:
            assert "你迟到了整整一个小时" not in s["visual_prompt"]
            assert "speaking" in s["visual_prompt"] or "mouth" in s["visual_prompt"]
    assert any(c in s["character_names"] for s in shots for c in ("林晚", "陈默"))


def test_planner_binds_existing_character_and_scene_cards(client):
    pid = client.post("/api/v1/projects", json={"name": "正反打测试剧", "aspect_ratio": "16:9"}).json()["id"]
    ch = client.post(f"/api/v1/projects/{pid}/characters", json={"name": "林晚", "description": "25岁短发女侦探，穿深灰色风衣"}).json()
    sc = client.post(f"/api/v1/projects/{pid}/scenes", json={"name": "深夜咖啡馆", "location": "老城区街角咖啡馆"}).json()

    script = (
        "深夜咖啡馆\n"
        "林晚：“东西带来了吗？”\n"
        "陈默：“带来了，但我劝你别打开。”\n"
        "林晚低头看着桌上的铁盒。\n"
    )
    client.post(f"/api/v1/projects/{pid}/scripts", json={"input_type": "script", "content": script})
    job = client.post(f"/api/v1/projects/{pid}/storyboard-jobs", json={"target_shot_count": 4, "preserve_existing": False}).json()
    assert job["status"] == "succeeded", job.get("error_message")
    shots = client.get(f"/api/v1/projects/{pid}/shots").json()
    assert len(shots) == 4
    # Scene card 深夜咖啡馆 is auto-bound by scene_label match
    assert any(s["scene_id"] == sc["id"] for s in shots)
    # Character card 林晚 is auto-bound on her dialogue shot
    lin_shots = [s for s in shots if "林晚" in s["action"]]
    assert lin_shots and all(ch["id"] in s["character_ids"] for s in lin_shots)


def test_openai_compatible_fallback_on_response_format_400(monkeypatch):
    prov = OpenAICompatibleProvider("http://127.0.0.1:19999/v1", "secret-key-123", "test-model")
    calls: list[dict] = []

    class FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"choices": [{"message": {"content": '{"ok": true}'}}]}).encode("utf-8")

    def fake_urlopen(req, timeout=None):
        body = json.loads(req.data.decode("utf-8"))
        calls.append(body)
        if "response_format" in body:
            err_body = b'{"error":{"message":"response_format json_object is not supported on this model"}}'
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(err_body))
        return FakeResp()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    out = prov.complete("sys", "usr", timeout_s=5)
    assert json.loads(out)["ok"] is True
    assert len(calls) == 2
    assert "response_format" in calls[0] and "response_format" not in calls[1]


def test_openai_compatible_http_error_hides_api_key(monkeypatch):
    prov = OpenAICompatibleProvider("http://127.0.0.1:19999/v1", "sk-supersecret999", "wrong-model")

    def fake_urlopen(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b'{"error":{"message":"Invalid API key sk-supersecret999"}}'))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    import pytest

    from app.adapters.llm import LLMError
    with pytest.raises(LLMError) as ei:
        prov.complete("sys", "usr")
    assert "401" in str(ei.value)
    assert "sk-supersecret999" not in str(ei.value)


def test_llm_settings_api_masks_key(client, monkeypatch, tmp_path):
    import app.adapters.llm as llm_mod
    monkeypatch.setattr(llm_mod, "_llm_config_path", lambda: tmp_path / "llm_config.json")

    r = client.put("/api/v1/settings/llm", json={
        "provider": "openai_compatible", "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5", "api_key": "ollama-local-key-abcdef", "timeout_s": 90,
    })
    assert r.status_code == 200
    data = r.json()
    assert data["api_key_configured"] is True and "abcdef"[-4:] in data["api_key_hint"]
    assert "ollama-local-key-abcdef" not in r.text
    # Empty api_key on second save preserves previously stored key
    r2 = client.put("/api/v1/settings/llm", json={
        "provider": "mock", "base_url": "", "model": "", "api_key": "",
    })
    assert r2.status_code == 200 and r2.json()["api_key_configured"] is True


def test_offline_planner_pure_english_visual_prompts_and_adverb_speaker():
    from app.services.script_storyboard import build_script_storyboard

    script = (
        "内景·深夜咖啡馆·夜\n"
        "林晚：“东西带来了吗？”\n"
        "陈默低声说：“带来了，但我劝你别现在打开。”\n"
        "林晚低头看着桌上的铁盒，手指收紧。\n"
        "外景·雨夜街头·夜\n"
        "陈默推开门冲进雨里，回头望了一眼。\n"
        "林晚追出门外：“陈默，你给我站住！”\n"
    )
    draft = build_script_storyboard(script, 10)
    assert draft is not None
    assert [sc["summary"] for sc in draft["scenes"]] == ["深夜咖啡馆", "雨夜街头"]
    speakers = {n for s in draft["shots"] for n in s["character_names"]}
    assert "陈默低声" not in speakers
    assert "陈默" in speakers and "林晚" in speakers
    for s in draft["shots"]:
        assert not any("一" <= ch <= "龥" for ch in s["visual_prompt"]), s["visual_prompt"]
    chase_dialogue = [s for s in draft["shots"] if "你给我站住" in s["action"]]
    assert chase_dialogue, [s["action"] for s in draft["shots"]]
    assert chase_dialogue[0]["character_names"] == ["林晚"]
