"""Auto-generate Character / Scene cards from a script (AI 导演 / 剧本 page)."""
import json


class _AssetsProvider:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def complete(self, system_prompt, user_prompt, *, timeout_s=None):
        self.calls.append(user_prompt)
        return json.dumps(self.payload, ensure_ascii=False)


class _BrokenProvider:
    def complete(self, system_prompt, user_prompt, *, timeout_s=None):
        return "not json at all"


def _setup_llm(monkeypatch, provider):
    from app.services import script_assets
    eff = {"provider": "openai_compatible", "base_url": "http://127.0.0.1:9", "api_key": "k", "model": "m", "timeout_s": 30}
    monkeypatch.setattr(script_assets, "get_effective_llm_settings", lambda: eff)
    monkeypatch.setattr(script_assets, "get_llm_provider", lambda name=None: provider)


def _project(client, name="角色场景测试"):
    return client.post("/api/v1/projects", json={"name": name, "aspect_ratio": "16:9"}).json()["id"]


def test_generate_script_assets_creates_cards_and_reuses_existing(client, monkeypatch):
    payload = {
        "characters": [
            {"name": "小灰", "description": "灰色小狐狸", "appearance_en": "a small grey fox", "wardrobe_en": "none"},
            {"name": "石石", "description": "洞穴男孩", "appearance_en": "a small cave boy", "wardrobe_en": "brown fur tunic"},
        ],
        "scenes": [
            {"scene_label": "SC01", "name": "雨夜石洞", "location": "山洞", "summary": "夜晚下雨的洞穴",
             "environment_en": "a stone cave at night", "lighting_en": "warm firelight"},
        ],
    }
    prov = _AssetsProvider(payload)
    _setup_llm(monkeypatch, prov)
    pid = _project(client)

    r = client.post(f"/api/v1/projects/{pid}/script-assets", json={"content": "男孩和狐狸在雨夜的石洞里烤火。", "input_type": "script"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert set(body["assets"]["created_characters"]) == {"小灰", "石石"}
    assert body["assets"]["created_scenes"] == ["雨夜石洞"]
    assert prov.calls and "男孩和狐狸在雨夜的石洞里烤火" in prov.calls[0]

    chars = {c["name"]: c for c in client.get(f"/api/v1/projects/{pid}/characters").json()}
    assert chars["小灰"]["appearance"]["en"] == "a small grey fox"
    assert chars["石石"]["wardrobe"]["en"] == "brown fur tunic"
    scenes = {s["name"]: s for s in client.get(f"/api/v1/projects/{pid}/scenes").json()}
    assert scenes["雨夜石洞"]["environment"]["en"] == "a stone cave at night"
    assert scenes["雨夜石洞"]["lighting"]["en"] == "warm firelight"

    # Manual card text is never overwritten; same names are reused instead of duplicated
    client.patch(f"/api/v1/characters/{chars['小灰']['id']}", json={"description": "手动写的小灰人设"})
    again = client.post(f"/api/v1/projects/{pid}/script-assets", json={"content": "男孩和狐狸在雨夜的石洞里烤火。"})
    assert again.status_code == 200, again.text
    a2 = again.json()["assets"]
    assert a2["created_characters"] == [] and a2["created_scenes"] == []
    assert set(a2["reused_characters"]) == {"小灰", "石石"} and a2["reused_scenes"] == ["雨夜石洞"]
    chars2 = {c["name"]: c for c in client.get(f"/api/v1/projects/{pid}/characters").json()}
    assert len(chars2) == 2 and chars2["小灰"]["description"] == "手动写的小灰人设"


def test_generate_script_assets_requires_content_and_real_llm(client, monkeypatch):
    from app.services import script_assets
    pid = _project(client, "空脚本测试")

    empty = client.post(f"/api/v1/projects/{pid}/script-assets", json={"content": "   "})
    assert empty.status_code == 422

    # No real LLM configured -> explicit error, never silently invent cards
    monkeypatch.setattr(script_assets, "get_effective_llm_settings", lambda: {"provider": "mock", "base_url": ""})
    no_llm = client.post(f"/api/v1/projects/{pid}/script-assets", json={"content": "一段故事"})
    assert no_llm.status_code == 400 and no_llm.json()["error"]["code"] == "LLM_NOT_CONFIGURED"
    assert client.get(f"/api/v1/projects/{pid}/characters").json() == []
    assert client.get(f"/api/v1/projects/{pid}/scenes").json() == []

    # Broken LLM output -> 502 (script text used when content omitted still falls back to latest revision)
    client.post(f"/api/v1/projects/{pid}/scripts", json={"input_type": "script", "content": "保存过的剧本内容"})
    _setup_llm(monkeypatch, _BrokenProvider())
    bad = client.post(f"/api/v1/projects/{pid}/script-assets", json={})
    assert bad.status_code == 502 and bad.json()["error"]["code"] == "ASSET_GENERATION_FAILED"
