import json
import re

CJK = re.compile(r"[\u3400-\u9fff]")

FAKE_DRAFT = {
    "story_summary": "雨夜咖啡馆里的交易与追逐",
    "characters": [
        {"name": "林晚", "description": "28岁女侦探", "appearance_en": "a 28-year-old East Asian woman with a sharp short black bob",
         "wardrobe_en": "a charcoal grey trench coat over a black turtleneck"},
        {"name": "陈默", "description": "神秘线人", "appearance_en": "a lean man in his mid-thirties with gold-rimmed glasses",
         "wardrobe_en": "a worn black leather jacket"},
    ],
    "scenes": [
        {"scene_label": "SC01", "name": "深夜咖啡馆", "location": "老城区街角", "summary": "深夜，暖黄灯光",
         "environment_en": "a quiet old-town coffee shop with wooden tables and rain-streaked windows", "lighting_en": "late night, warm tungsten practical lamps"},
        {"scene_label": "SC02", "name": "雨夜街头", "location": "咖啡馆门外", "summary": "大雨中的街道",
         "environment_en": "a narrow wet street with neon reflections", "lighting_en": "night, cold blue neon and rain"},
    ],
    "shots": [
        {"scene_label": "SC01", "shot_size": "wide", "camera_angle": "eye_level", "camera_motion": "dolly_in",
         "action": "林晚与陈默隔桌对坐", "visual_prompt": "Cinematic wide shot of a woman in a charcoal trench coat facing a man with gold-rimmed glasses across a wooden table, rain on the windows",
         "character_names": ["林晚", "陈默"], "narrative_purpose": "定场", "duration_ms": 4000},
        {"scene_label": "SC02", "shot_size": "medium", "camera_angle": "eye_level", "camera_motion": "tracking",
         "action": "陈默冲进雨里", "visual_prompt": "Tracking medium shot of a man in a black leather jacket running into heavy rain on a neon-lit street",
         "character_names": ["陈默"], "narrative_purpose": "追逐", "duration_ms": 3000},
    ],
}


class FakeProvider:
    def complete(self, system_prompt, user_prompt, *, timeout_s=None):
        assert "characters" in system_prompt and "appearance_en" in system_prompt
        return json.dumps(FAKE_DRAFT, ensure_ascii=False)


def _setup(client, monkeypatch, preserve):
    import app.api.routes as routes
    monkeypatch.setattr(routes, "get_llm_provider", lambda *a, **k: FakeProvider())
    pid = client.post("/api/v1/projects", json={"name": "自动建卡测试", "aspect_ratio": "16:9"}).json()["id"]
    client.post(f"/api/v1/projects/{pid}/scripts", json={"input_type": "script", "content": "林晚：东西带来了吗？\n陈默：带来了。"})
    job = client.post(f"/api/v1/projects/{pid}/storyboard-jobs", json={"target_shot_count": 2, "preserve_existing": preserve}).json()
    assert job["status"] == "succeeded", job
    return pid, job


def test_llm_draft_auto_creates_and_binds_cards_without_duplicates(client, monkeypatch):
    pid, job = _setup(client, monkeypatch, preserve=True)
    r = client.post(f"/api/v1/jobs/{job['job_id']}/apply?mode=append")
    assert r.status_code == 201
    assert sorted(r.json()["assets"]["created_characters"]) == ["林晚", "陈默"]
    assert sorted(r.json()["assets"]["created_scenes"]) == ["深夜咖啡馆", "雨夜街头"]

    chars = {c["name"]: c for c in client.get(f"/api/v1/projects/{pid}/characters").json()}
    scenes = {s["name"]: s for s in client.get(f"/api/v1/projects/{pid}/scenes").json()}
    assert chars["林晚"]["appearance"]["en"].startswith("a 28-year-old")
    assert chars["陈默"]["wardrobe"]["en"] == "a worn black leather jacket"
    assert scenes["雨夜街头"]["lighting"]["en"].startswith("night")

    shots = client.get(f"/api/v1/projects/{pid}/shots").json()
    assert shots[0]["scene_id"] == scenes["深夜咖啡馆"]["id"]
    assert set(shots[0]["character_ids"]) == {chars["林晚"]["id"], chars["陈默"]["id"]}
    assert shots[1]["scene_id"] == scenes["雨夜街头"]["id"]

    # Importing again reuses existing cards instead of duplicating them
    r2 = client.post(f"/api/v1/jobs/{job['job_id']}/apply?mode=append").json()
    assert r2["assets"]["created_characters"] == [] and sorted(r2["assets"]["reused_characters"]) == ["林晚", "陈默"]
    assert len(client.get(f"/api/v1/projects/{pid}/characters").json()) == 2
    assert len(client.get(f"/api/v1/projects/{pid}/scenes").json()) == 2


def test_backfill_assets_for_already_imported_shots(client, monkeypatch):
    pid, job = _setup(client, monkeypatch, preserve=True)
    client.post(f"/api/v1/jobs/{job['job_id']}/apply?mode=append&create_assets=false")
    assert client.get(f"/api/v1/projects/{pid}/characters").json() == []
    r = client.post(f"/api/v1/jobs/{job['job_id']}/assets")
    assert r.status_code == 200, r.text
    assert r.json()["bound_shot_count"] == 2
    shots = client.get(f"/api/v1/projects/{pid}/shots").json()
    assert all(s["scene_id"] for s in shots) and all(s["character_ids"] for s in shots)


def test_replace_job_auto_creates_cards(client, monkeypatch):
    pid, _ = _setup(client, monkeypatch, preserve=False)
    assert len(client.get(f"/api/v1/projects/{pid}/characters").json()) == 2
    assert all(s["scene_id"] for s in client.get(f"/api/v1/projects/{pid}/shots").json())


def test_compiled_prompts_are_english_and_model_specific(client, monkeypatch):
    pid, _ = _setup(client, monkeypatch, preserve=False)
    shot = client.get(f"/api/v1/projects/{pid}/shots").json()[0]
    models = {m["model_key"]: m for m in client.get("/api/v1/model-versions").json()["items"]}
    keys = ["gemini-omni-1.2-flash", "doubao-seedance-2-0-260128", "gen4.5", "kling-3.0", "ltx-2.5", "minimax-h3-tela"]
    items = client.post("/api/v1/prompts/compile", json={"shot_ids": [shot["id"]], "model_version_ids": [models[k]["id"] for k in keys]}).json()["items"]
    by_key = {next(k for k in keys if models[k]["id"] == i["model_version_id"]): i for i in items}
    assert len(by_key) == len(keys)
    for k, item in by_key.items():
        prompt = item["positive_prompt"]
        assert not CJK.search(prompt), (k, prompt)
        assert "sharp short black bob" in prompt, (k, prompt)  # character English appearance injected
        assert "rain-streaked windows" in prompt, (k, prompt)  # scene English environment injected
        assert not any("PROMPT_NOT_ENGLISH" in w for w in item["warnings"]), k
    assert len({i["positive_prompt"] for i in by_key.values()}) == len(keys)  # model-specific structure
    assert by_key["gen4.5"]["positive_prompt"].startswith("Slow dolly-in push:")
    assert len(by_key["gen4.5"]["positive_prompt"]) <= 1000
    ltx = by_key["ltx-2.5"]
    assert ltx["negative_prompt"] and (ltx["suggested_parameters"]["length"] - 1) % 8 == 0 and ltx["suggested_parameters"]["fps"] == 24
    h3 = by_key["minimax-h3-tela"]
    assert (h3["suggested_parameters"]["length"] - 5) % 17 == 0 and h3["suggested_parameters"]["length"] >= 73


def test_chinese_only_shot_warns_not_english(client):
    models = {m["model_key"]: m for m in client.get("/api/v1/model-versions").json()["items"]}
    pid = client.post("/api/v1/projects", json={"name": "中文镜头"}).json()["id"]
    s = client.post(f"/api/v1/projects/{pid}/shots", json={"order_index": 0, "start_ms": 0, "duration_ms": 5000, "action": "女孩在雨中撑伞旋转"}).json()
    item = client.post("/api/v1/prompts/compile", json={"shot_ids": [s["id"]], "model_version_ids": [models["ltx-2.5"]["id"]]}).json()["items"][0]
    assert any("PROMPT_NOT_ENGLISH" in w for w in item["warnings"])


def test_tela_h3_template_uses_english_visual_and_card_descriptions(client, monkeypatch):
    from app.db.models import Shot
    from app.services.tela import compile_h3_prompt

    pid, _ = _setup(client, monkeypatch, preserve=False)
    shot_id = client.get(f"/api/v1/projects/{pid}/shots").json()[0]["id"]
    import app.main as main_mod
    with main_mod.SessionLocal() as db:
        shot = db.get(Shot, shot_id)
        text = compile_h3_prompt(shot, None, list(shot.characters or []), shot.scene, {})
    # Shot without reference images -> official T2VA three-field structure
    assert "integrated_multimodal_description:" in text and "overall_soundscape:" in text
    assert "subject_definitions:" not in text
    assert not CJK.search(text), text
    assert "sharp short black bob" in text and "rain-streaked windows" in text


def test_comfyui_default_prompt_includes_english_cards(client, monkeypatch):
    from app.db.models import Shot
    from app.services.model_registry import english_default_prompt

    pid, _ = _setup(client, monkeypatch, preserve=False)
    shot = client.get(f"/api/v1/projects/{pid}/shots").json()[0]
    shot_id = shot["id"]
    # This test checks compilation of an already prepared visual prompt.
    saved = client.patch(f"/api/v1/shots/{shot_id}", json={
        "expected_version": shot["version"], "changes": {"director_notes": FAKE_DRAFT["shots"][0]["visual_prompt"]},
    })
    assert saved.status_code == 200
    import app.main as main_mod
    with main_mod.SessionLocal() as db:
        text = english_default_prompt(db, db.get(Shot, shot_id))
    assert text.startswith("Cinematic wide shot") and "charcoal grey trench coat" in text and not CJK.search(text)
