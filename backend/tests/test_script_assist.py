import json
from unittest.mock import patch


def test_script_assist_generate_offline(client):
    with patch("app.services.script_writer.get_effective_llm_settings", return_value={"provider": "mock"}):
        res = client.post("/api/v1/script/assist", json={"mode": "generate", "content_type": "script", "idea": "海边小镇的夏天"})
    assert res.status_code == 200
    d = res.json()
    assert d["ok"] is True and d["used_llm"] is False and "第一场" in d["text"]

    # optimize offline never mangles user's existing text
    orig = "我的原始歌词片段，不想被乱改。"
    res2 = client.post("/api/v1/script/assist", json={"mode": "optimize", "content_type": "lyrics", "existing_text": orig}).json()
    assert res2["text"] == orig and res2["used_llm"] is False


def test_script_assist_generate_and_optimize_with_llm(client):
    cfg = {"provider": "openai_compatible", "base_url": "http://127.0.0.1:9999/v1", "api_key": "k", "model": "demo-llm", "timeout_s": 60}
    fake_llm_reply = json.dumps({"title": "雨夜咖啡馆", "text": "内景·深夜咖啡馆·夜\n林晚：“你来了。”", "summary": "悬疑相遇"}, ensure_ascii=False)
    with patch("app.services.script_writer.get_effective_llm_settings", return_value=cfg), \
         patch("app.services.script_writer.get_llm_provider") as gp:
        provider = gp.return_value
        provider.complete.return_value = fake_llm_reply

        r = client.post("/api/v1/script/assist", json={"mode": "generate", "content_type": "script", "idea": "雨夜神秘交易"})
        assert r.status_code == 200
        d = r.json()
        assert d["ok"] is True and d["used_llm"] is True and d["title"] == "雨夜咖啡馆" and "林晚" in d["text"]

        # markdown fenced JSON should also be parsed
        provider.complete.return_value = "```json\n" + fake_llm_reply + "\n```"
        r2 = client.post("/api/v1/script/assist", json={"mode": "optimize", "content_type": "script", "existing_text": "旧文本", "instruction": "更紧凑"}).json()
        assert r2["ok"] is True and r2["used_llm"] is True


def test_script_assist_llm_failure_keeps_original(client):
    cfg = {"provider": "openai_compatible", "base_url": "http://127.0.0.1:9999/v1", "api_key": "k", "model": "demo", "timeout_s": 60}
    with patch("app.services.script_writer.get_effective_llm_settings", return_value=cfg), \
         patch("app.services.script_writer.get_llm_provider") as gp:
        from app.adapters.llm import LLMError
        gp.return_value.complete.side_effect = LLMError("connection refused")
        r = client.post("/api/v1/script/assist", json={"mode": "optimize", "content_type": "lyrics", "existing_text": "原歌词"}).json()
        assert r["ok"] is False and r["text"] == "" and "原歌词" not in r.get("note", "")
        assert "connection refused" in r["note"]
