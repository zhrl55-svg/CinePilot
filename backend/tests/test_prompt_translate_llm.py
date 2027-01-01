"""Translation channel: plain-text completion (no JSON response_format) and JSON-wrapper unwrapping."""


class _TextProvider:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def complete(self, system_prompt, user_prompt, *, timeout_s=None):
        self.calls.append("complete")
        return '{"content": "WRONG_JSON_CHANNEL"}'

    def complete_text(self, system_prompt, user_prompt, *, timeout_s=None, temperature=0.2):
        self.calls.append("complete_text")
        return self.reply


class _LegacyProvider:
    def __init__(self, reply):
        self.reply = reply

    def complete(self, system_prompt, user_prompt, *, timeout_s=None):
        return self.reply


def test_complete_text_omits_json_response_format(monkeypatch):
    from app.adapters.llm import OpenAICompatibleProvider

    prov = OpenAICompatibleProvider("http://127.0.0.1:9", "sk-test", "group/smart-split")
    captured = {}

    def fake_send(payload, timeout_s):
        captured.update(payload)
        return {"choices": [{"message": {"content": "plain english"}}]}

    monkeypatch.setattr(prov, "_send_chat", fake_send)
    out = prov.complete_text("sys", "中文", timeout_s=5)
    assert out == "plain english"
    assert "response_format" not in captured
    assert captured["messages"][1]["content"] == "中文"


def test_unwrap_translation_text_handles_json_wrapper_and_fences():
    from app.services.prompt_translate import _unwrap_translation_text

    assert _unwrap_translation_text('{"type":"json_object","content":"一位女子站在霓虹街道上"}') == "一位女子站在霓虹街道上"
    assert _unwrap_translation_text('```json\n{"translation": "A woman spins in the rain."}\n```') == "A woman spins in the rain."
    assert _unwrap_translation_text("```\nplain text\n```") == "plain text"
    assert _unwrap_translation_text('"quoted english"') == "quoted english"


def test_translate_uses_plain_text_channel_and_unwraps_json(monkeypatch):
    from app.services import prompt_translate as pt

    eff = {"provider": "openai_compatible", "base_url": "http://x", "api_key": "k", "model": "m", "timeout_s": 30}
    monkeypatch.setattr(pt, "get_effective_llm_settings", lambda: eff)

    # Preferred plain-text channel: no JSON response_format, output used verbatim
    prov = _TextProvider('{"type":"json_object","content":"一位女子站在霓虹街道上"}')
    monkeypatch.setattr(pt, "get_llm_provider", lambda name: prov)
    res = pt.translate_to_chinese("A woman stands on a neon street at night.")
    assert res["used_llm"] is True and res["chinese"] == "一位女子站在霓虹街道上"
    assert prov.calls == ["complete_text"]

    # Fallback provider without complete_text: a JSON-wrapped reply from complete() is still unwrapped
    monkeypatch.setattr(pt, "get_llm_provider", lambda name: _LegacyProvider('{"type":"json_object","content":"A woman spins under neon lights in the rain."}'))
    res2 = pt.translate_to_english("女孩在霓虹灯下雨中旋转")
    assert res2["used_llm"] is True and res2["english"] == "A woman spins under neon lights in the rain."
    assert "{" not in res2["english"]

    # Chinese -> English on the plain-text channel
    prov_en = _TextProvider("A woman spins slowly under neon lights in the rain, looking back with a gentle smile.")
    monkeypatch.setattr(pt, "get_llm_provider", lambda name: prov_en)
    res3 = pt.translate_to_english("女孩在霓虹灯下雨中旋转")
    assert res3["used_llm"] is True and res3["english"].startswith("A woman spins slowly")
    assert prov_en.calls == ["complete_text"]
