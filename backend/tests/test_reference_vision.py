"""Vision descriptions of reference / keyframe images and official model prompt templates."""
import json
import re

CJK = re.compile(r"[\u3400-\u9fff]")
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

VISION_REPLY = json.dumps({
    "summary": "A young woman in a red wool coat stands on a rainy neon street at night.",
    "subjects": [
        "a young woman with long chestnut hair, wearing a red wool coat and black boots, holding a transparent umbrella, calm expression"
    ],
    "scene": "a wet city street with glowing neon signs and rain puddles",
    "lighting": "night, cold blue neon with warm red reflections",
    "camera": "medium shot, slight low angle, shallow depth of field",
    "action": "standing still and looking slightly to the left",
    "style": "cinematic photorealistic film still",
    "text_in_image": "",
}, ensure_ascii=False)


VISION_REPLY_2 = json.dumps({
    "summary": "A young man in a blue linen shirt stands on a sunny beach at noon.",
    "subjects": [
        "a young man with short blond hair, wearing a blue linen shirt and beige shorts, relaxed smile"
    ],
    "scene": "a sunny sandy beach with turquoise sea and palm trees",
    "lighting": "bright midday sunlight, warm golden tones",
    "camera": "wide shot, eye level",
    "action": "standing and looking toward the sea",
    "style": "cinematic photorealistic film still",
    "text_in_image": "",
}, ensure_ascii=False)


class FakeVisionProvider:
    def __init__(self, replies=None):
        self.calls = []
        self.replies = list(replies or [VISION_REPLY])

    def complete_vision(self, system_prompt, user_text, image_data_url, *, timeout_s=None):
        self.calls.append({"system": system_prompt, "user": user_text, "image": image_data_url[:32]})
        idx = min(len(self.calls) - 1, len(self.replies) - 1)
        return "```json\n" + self.replies[idx] + "\n```"


def _make_shot(client, duration_ms=3000):
    pid = client.post("/api/v1/projects", json={"name": "识图测试", "aspect_ratio": "16:9"}).json()["id"]
    shot = client.post(f"/api/v1/projects/{pid}/shots", json={
        "order_index": 0, "start_ms": 0, "duration_ms": duration_ms,
        "action": "女孩在雨中撑伞旋转", "shot_size": "medium", "camera_angle": "eye_level", "camera_motion": "dolly_in",
    }).json()
    return pid, shot


def _upload(client, shot_id, name="a.png", role="reference"):
    r = client.post(f"/api/v1/shots/{shot_id}/reference-images?filename={name}&role={role}", content=PNG, headers={"Content-Type": "image/png"})
    assert r.status_code == 201, r.text
    return r.json()


def _attach_blank_cards(pid, shot_id):
    import app.main as main_mod
    from app.db.models import Character, Scene, Shot, ShotCharacter

    with main_mod.SessionLocal() as db:
        c = Character(project_id=pid, name="女主", description="女孩", appearance={}, wardrobe={})
        sc = Scene(project_id=pid, name="雨夜街头", location="街角", description="", environment={}, lighting={})
        db.add_all([c, sc])
        db.flush()
        shot = db.get(Shot, shot_id)
        shot.scene_id = sc.id
        db.add(ShotCharacter(shot_id=shot_id, character_id=c.id))
        db.commit()
        return c.id, sc.id


def test_slow_vision_analysis_does_not_block_concurrent_writes(client, db_session_factory, monkeypatch):
    """Vision LLM calls must not hold the SQLite write lock: adding another reference image while the
    previous batch is still being described must not stall or fail with 'database is locked'."""
    import sqlite3

    from app.services import image_vision

    db_file = db_session_factory.kw["bind"].url.database

    class SlowProvider:
        def __init__(self):
            self.calls = 0
            self.write_errors = []

        def complete_vision(self, system_prompt, user_text, image_data_url, *, timeout_s=None):
            self.calls += 1
            if self.calls == 2:
                # While image #2 is being described, simulate another request writing to the DB (new upload / role patch)
                con = sqlite3.connect(db_file, timeout=0.5)
                try:
                    con.execute("UPDATE shots SET action = action WHERE id = (SELECT id FROM shots LIMIT 1)")
                    con.commit()
                except Exception as exc:
                    self.write_errors.append(exc)
                finally:
                    con.close()
            return VISION_REPLY

    fake = SlowProvider()
    monkeypatch.setattr(image_vision, "_default_provider", lambda: fake)
    _pid, shot = _make_shot(client)
    _upload(client, shot["id"], "a.png", "reference")
    _upload(client, shot["id"], "b.png", "reference")

    r = client.post(f"/api/v1/shots/{shot['id']}/reference-images/analyze", json={})
    assert r.status_code == 200, r.text
    assert r.json()["analyzed"] == 2 and fake.calls == 2
    assert fake.write_errors == [], f"concurrent DB write was blocked while vision LLM was running: {fake.write_errors}"


def test_compiled_prompt_skips_vision_when_shot_analysis_is_running(client, monkeypatch):
    """A page load must not start a duplicate (slow) vision call while the same shot is already being analyzed."""
    from app.services import image_vision

    fake = FakeVisionProvider()
    monkeypatch.setattr(image_vision, "_default_provider", lambda: fake)
    _pid, shot = _make_shot(client)
    _upload(client, shot["id"], "a.png", "reference")

    lock = image_vision.shot_analysis_lock(shot["id"])
    assert lock.acquire(blocking=False)
    try:
        r = client.get(f"/api/v1/shots/{shot['id']}/compiled-prompt?engine=tela")
        assert r.status_code == 200, r.text
        assert fake.calls == []
    finally:
        lock.release()
    # Once the in-flight analysis finishes (lock released), the next call describes the image normally
    r2 = client.get(f"/api/v1/shots/{shot['id']}/compiled-prompt?engine=tela")
    assert r2.status_code == 200 and len(fake.calls) == 1


def test_analyze_reference_images_fills_cards_and_compiles_prompts(client, monkeypatch):
    import app.main as main_mod
    from app.db.models import Character, Scene
    from app.services import image_vision

    fake = FakeVisionProvider()
    monkeypatch.setattr(image_vision, "_default_provider", lambda: fake)

    pid, shot = _make_shot(client)
    cid, sid = _attach_blank_cards(pid, shot["id"])
    ff = _upload(client, shot["id"], "first.png", "first_frame")
    ref = _upload(client, shot["id"], "hero.png", "reference")

    r = client.post(f"/api/v1/shots/{shot['id']}/reference-images/analyze", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["vision_available"] is True and body["analyzed"] == 2 and body["remaining"] == 0
    assert len(fake.calls) == 2
    assert fake.calls[0]["image"].startswith("data:image/png;base64,")
    assert "first frame" in fake.calls[0]["user"].lower()
    items = {i["id"]: i for i in body["items"]}
    assert "red wool coat" in items[ff["id"]]["vision_summary"]
    assert items[ref["id"]]["vision"]["subjects"] and not CJK.search(items[ref["id"]]["vision_description"])
    assert body["cards_updated"] is True

    # Blank English card fields were filled from the image descriptions (vision subjects/scene/lighting)
    with main_mod.SessionLocal() as db:
        c = db.get(Character, cid)
        s = db.get(Scene, sid)
        assert "red wool coat" in (c.appearance or {}).get("en", "")
        assert "neon" in (s.environment or {}).get("en", "")
        assert "neon" in (s.lighting or {}).get("en", "")

    # Cached: second call skips without calling the vision model again
    again = client.post(f"/api/v1/shots/{shot['id']}/reference-images/analyze", json={}).json()
    assert again["analyzed"] == 0 and again["skipped"] == 2 and len(fake.calls) == 2

    # Force single re-analysis
    one = client.post(f"/api/v1/reference-images/{ref['id']}/analyze").json()
    assert one["status"] == "analyzed" and one["analyzed"] == 1 and len(fake.calls) == 3

    # Tela compiled prompt (engine=tela): first frame present -> official I2VA alignment + three-field body
    compiled = client.get(f"/api/v1/shots/{shot['id']}/compiled-prompt?engine=tela").json()
    text = compiled["prompt"]
    assert not CJK.search(text), text
    assert text.startswith("For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\nintegrated_multimodal_description:")
    assert "overall_soundscape:" in text and "non_diegetic_music: N/A" in text
    assert "red wool coat" in text and "neon" in text
    assert "subject_definitions:" not in text


def test_replace_reference_image_refreshes_auto_cards_and_prompt(client, monkeypatch):
    import app.main as main_mod
    from app.db.models import Character, Scene
    from app.services import image_vision

    fake = FakeVisionProvider([VISION_REPLY, VISION_REPLY_2])
    monkeypatch.setattr(image_vision, "_default_provider", lambda: fake)
    pid, shot = _make_shot(client)
    cid, sid = _attach_blank_cards(pid, shot["id"])
    ref = _upload(client, shot["id"], "hero.png", "reference")
    first = client.post(f"/api/v1/shots/{shot['id']}/reference-images/analyze", json={}).json()
    assert first["analyzed"] == 1 and first["cards_updated"] is True
    with main_mod.SessionLocal() as db:
        c = db.get(Character, cid)
        s = db.get(Scene, sid)
        assert "red wool coat" in c.appearance["en"]
        assert c.appearance["en_auto"] == c.appearance["en"]  # auto-filled provenance marker
        assert "neon" in s.environment["en"] and s.environment["en_auto"] == s.environment["en"]

    # Replace the image in place (same id/role/order): vision cache cleared, stale auto-filled card text removed
    rep = client.post(
        f"/api/v1/reference-images/{ref['id']}/replace?filename=new.png",
        content=PNG + b"\x01", headers={"Content-Type": "image/png"},
    )
    assert rep.status_code == 200, rep.text
    body = rep.json()
    assert body["item"]["id"] == ref["id"] and body["item"]["vision"] is None
    assert body["item"]["original_name"] == "new.png" and body["cards_updated"] is True
    with main_mod.SessionLocal() as db:
        c = db.get(Character, cid)
        s = db.get(Scene, sid)
        assert "en" not in (c.appearance or {}) and "en_auto" not in (c.appearance or {})
        assert "en" not in (s.environment or {}) and "en" not in (s.lighting or {})

    # Analyzing the new image updates the cards and the compiled prompt to the new picture
    second = client.post(f"/api/v1/shots/{shot['id']}/reference-images/analyze", json={}).json()
    assert second["analyzed"] == 1 and second["cards_updated"] is True
    with main_mod.SessionLocal() as db:
        c = db.get(Character, cid)
        s = db.get(Scene, sid)
        assert "blue linen shirt" in c.appearance["en"]
        assert "sunny sandy beach" in s.environment["en"]
        assert "bright midday sunlight" in s.lighting["en"]
    prompt = client.get(f"/api/v1/shots/{shot['id']}/compiled-prompt?engine=tela").json()["prompt"]
    assert "blue linen shirt" in prompt and "sunny sandy beach" in prompt
    assert "red wool coat" not in prompt and "neon" not in prompt.lower()

    # Deleting the reference removes its auto-filled card text (no stale description remains)
    assert client.delete(f"/api/v1/reference-images/{ref['id']}").status_code == 204
    with main_mod.SessionLocal() as db:
        c = db.get(Character, cid)
        s = db.get(Scene, sid)
        assert "en" not in (c.appearance or {})
        assert "en" not in (s.environment or {}) and "en" not in (s.lighting or {})


def test_manual_english_card_text_is_not_overwritten_by_vision(client, monkeypatch):
    import app.main as main_mod
    from app.db.models import Character
    from app.services import image_vision

    fake = FakeVisionProvider()
    monkeypatch.setattr(image_vision, "_default_provider", lambda: fake)
    pid, shot = _make_shot(client)
    cid, _ = _attach_blank_cards(pid, shot["id"])
    with main_mod.SessionLocal() as db:
        c = db.get(Character, cid)
        c.appearance = {"en": "a custom user-written appearance in a yellow raincoat"}
        db.add(c)
        db.commit()
    _upload(client, shot["id"], "hero.png", "reference")
    r = client.post(f"/api/v1/shots/{shot['id']}/reference-images/analyze", json={}).json()
    assert r["analyzed"] == 1
    with main_mod.SessionLocal() as db:
        c = db.get(Character, cid)
        assert c.appearance["en"] == "a custom user-written appearance in a yellow raincoat"
        assert "en_auto" not in c.appearance
    # Prompt keeps the user's card text and also includes the image description (not overwritten)
    prompt = client.get(f"/api/v1/shots/{shot['id']}/compiled-prompt?engine=tela").json()["prompt"]
    assert "yellow raincoat" in prompt and "red wool coat" in prompt


def test_analyze_without_vision_llm_degrades_gracefully(client):
    pid, shot = _make_shot(client)
    _upload(client, shot["id"], "a.png", "reference")
    r = client.post(f"/api/v1/shots/{shot['id']}/reference-images/analyze", json={"force": True})
    assert r.status_code == 200
    body = r.json()
    assert body["vision_available"] is False and body["analyzed"] == 0
    assert "未配置" in body["message"]
    one = client.post(f"/api/v1/reference-images/{body['items'][0]['id']}/analyze").json()
    assert one["vision_available"] is False and one["status"] == "unavailable"


def test_compiled_prompt_endpoint_auto_describes_refs_once(client, monkeypatch):
    import app.main as main_mod
    from app.db.models import Character
    from app.services import image_vision

    fake = FakeVisionProvider()
    monkeypatch.setattr(image_vision, "_default_provider", lambda: fake)
    pid, shot = _make_shot(client)
    cid, _ = _attach_blank_cards(pid, shot["id"])
    _upload(client, shot["id"], "hero.png", "reference")

    first = client.get(f"/api/v1/shots/{shot['id']}/compiled-prompt?engine=tela").json()["prompt"]
    assert len(fake.calls) == 1
    assert not CJK.search(first)
    assert first.startswith("subject_definitions:\n") and "red wool coat" in first and "neon" in first
    assert "<Picture 1> ([Shot 1] reference image): fully_preserved - " in first

    # Cached: second request does not call the vision model again
    again = client.get(f"/api/v1/shots/{shot['id']}/compiled-prompt?engine=tela").json()["prompt"]
    assert len(fake.calls) == 1 and "red wool coat" in again
    with main_mod.SessionLocal() as db:
        assert "red wool coat" in (db.get(Character, cid).appearance or {}).get("en", "")


def test_tela_build_request_auto_describes_missing_refs(client, monkeypatch):
    import app.main as main_mod
    from app.db.models import Shot
    from app.services import image_vision
    from app.services.tela import build_request

    fake = FakeVisionProvider()
    monkeypatch.setattr(image_vision, "_default_provider", lambda: fake)
    pid, shot = _make_shot(client, duration_ms=3000)
    _attach_blank_cards(pid, shot["id"])
    _upload(client, shot["id"], "first.png", "first_frame")
    with main_mod.SessionLocal() as db:
        req = build_request(db, db.get(Shot, shot["id"]), {})
    assert len(fake.calls) == 1
    assert req["mode"] == "fl2va" and req["first_frame"].endswith(".png") and req["last_frame"] == ""
    assert not CJK.search(req["prompt"])
    assert req["prompt"].startswith(
        "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\n"
        "integrated_multimodal_description:"
    )
    assert "red wool coat" in req["prompt"] and "neon" in req["prompt"]


def test_ref2va_without_vision_still_labels_reference_pictures(client):
    pid, shot = _make_shot(client)
    _upload(client, shot["id"], "hero.png", "reference")
    r = client.get(f"/api/v1/shots/{shot['id']}/compiled-prompt?engine=tela")
    text = r.json()["prompt"]
    assert not CJK.search(text)
    assert text.startswith("subject_definitions:\n") and "<Picture 1>" in text
    assert "<Picture 1> ([Shot 1] reference image): fully_preserved - " in text


def test_h3_official_templates_all_variants():
    from app.services.h3_prompt import build_h3_prompt

    base = dict(
        visual_en="A woman turns slowly under an umbrella in a neon street.",
        characters_en=["a young woman in a red wool coat"],
        scene_en="a wet city street with glowing neon signs",
        shot_size="medium", camera_angle="eye_level", camera_motion="dolly_in", duration_s=5.0,
    )

    # T2VA: no alignment line, three core fields, natural-English camera motion
    t2 = build_h3_prompt(**base, mode="t2va")
    assert t2.startswith("integrated_multimodal_description: [Shot 1] Live-action, cinematic, medium shot, at eye level.")
    assert "\noverall_soundscape: " in t2 and t2.endswith("non_diegetic_music: N/A")
    assert "The camera pushes in with small amplitude at slow speed toward the subject." in t2
    assert "subject_definitions:" not in t2 and "detailed_description:" not in t2

    # I2VA: exact alignment line + blank line + three fields
    i2 = build_h3_prompt(**base, mode="fl2va", has_first=True, has_last=False, first_frame_en="A woman holds a red umbrella.")
    assert i2.startswith(
        "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\n"
        "integrated_multimodal_description:"
    )
    assert "The shot begins exactly on Picture 1" in i2 and "A woman holds a red umbrella" in i2

    # FL2VA: bare Picture 1 / Picture 2 / Shot N, S.SS = duration with two decimals
    fl = build_h3_prompt(**base, mode="fl2va", has_first=True, has_last=True,
                         first_frame_en="A woman holds a red umbrella.", last_frame_en="She spins under neon lights.")
    assert fl.startswith(
        "How the reference pictures align with the target video — Picture 1 (from Shot 1) aligns with the 0.00-second mark of the target video; "
        "Picture 2 (from Shot 1) aligns with the 5.00-second mark of the target video.\n\nintegrated_multimodal_description:"
    )
    assert "begins exactly on Picture 1" in fl and "ends exactly on Picture 2" in fl
    assert "<Picture 2>" not in fl  # base-mode body uses plain-English picture references

    # L2VA: bracketed <Picture 1> and [Shot N] in the alignment line only
    l2 = build_h3_prompt(**base, mode="fl2va", has_first=False, has_last=True, last_frame_en="She spins under neon lights.")
    assert l2.startswith(
        "How the reference pictures align with the target video — <Picture 1> (from [Shot 1]) aligns with the 5.00-second mark of the target video.\n\n"
        "integrated_multimodal_description:"
    )
    assert "finishes exactly on Picture 1" in l2

    # Ref2VA: six sections; <Picture N> cited inside subject/scene definitions; official retention format
    refs = [{
        "role": "reference", "summary": "A woman in a red coat on a rainy neon street.",
        "subjects": ["a young woman with long chestnut hair in a red wool coat"],
        "scene": "a wet city street with glowing neon signs", "lighting": "cold blue neon at night",
        "style": "cinematic photorealistic film still",
        "description_en": "A woman in a red coat on a rainy neon street. Visible subjects: a young woman in a red wool coat. Setting: a wet city street with glowing neon signs. Lighting: cold blue neon at night. Visual style: cinematic photorealistic film still.",
    }]
    rf = build_h3_prompt(**base, mode="ref2va", refs_vision=refs)
    order = ["subject_definitions:", "summary:", "retention_analysis:", "detailed_description:", "overall_soundscape:", "non_diegetic_music: N/A"]
    positions = [rf.index(name) for name in order]
    assert positions == sorted(positions), rf
    defs = rf.split("subject_definitions:\n", 1)[1].split("\n\nsummary:", 1)[0].splitlines()
    assert any(line.startswith("<Subject 1> is the character shown in <Picture 1>:") for line in defs)
    assert any(line.startswith("<Scene 1> is the setting") for line in defs)
    assert not any(line.startswith("<Picture 1>:") for line in defs)  # no standalone picture entry for content refs
    assert "[reference generation]" in rf
    retention = rf.split("retention_analysis:\n", 1)[1].split("\n\ndetailed_description:", 1)[0]
    assert "<Subject 1> (appears in [Shot 1]): fully_preserved - " in retention
    assert "<Picture 1> ([Shot 1] reference image): fully_preserved - " in retention
    detailed = rf.split("detailed_description:\n", 1)[1].split("\n\noverall_soundscape:", 1)[0]
    style_before = detailed.split("[Shot 1]", 1)[0]
    assert 1 <= len([s for s in re.split(r"(?<=[.!?])\s+", style_before.strip()) if s]) <= 2
    assert "The shot features <Subject 1>." in detailed and "Setting: <Scene 1>." in detailed
    assert not CJK.search(rf)

    # Reference images without vision captions still get <Picture N> labels cited in definitions/retention
    rf_plain = build_h3_prompt(**base, mode="ref2va", refs_vision=[{"role": "reference"}])
    assert rf_plain.startswith("subject_definitions:\n") and "<Picture 1>" in rf_plain
    assert "<Picture 1> ([Shot 1] reference image): fully_preserved - " in rf_plain
    assert not CJK.search(rf_plain)

    # Subject <-> picture binding follows description overlap even when reference-image order differs from card order
    refs_misordered = [
        {"role": "reference", "subjects": ["a small grey wolf cub with cream belly and pink inner ears"],
         "description_en": "A small grey wolf cub sits by a campfire."},
        {"role": "reference", "subjects": ["a lean teenage boy with messy dark hair and a bone hairpin"],
         "description_en": "A lean teenage boy crouches inside a stone cave."},
        {"role": "reference", "scene": "a stone cave interior with a low campfire",
         "description_en": "A stone cave interior with a low campfire."},
    ]
    rf_order = build_h3_prompt(
        **{**base, "characters_en": ["a lean teenage boy with messy dark hair and a bone hairpin", "a small grey wolf cub with cream belly"],
           "scene_en": "a stone cave interior with a low campfire"},
        mode="ref2va", refs_vision=refs_misordered,
    )
    defs_order = rf_order.split("subject_definitions:\n", 1)[1].split("\n\nsummary:", 1)[0].splitlines()
    boy = next(line for line in defs_order if line.startswith("<Subject 1>"))
    wolf = next(line for line in defs_order if line.startswith("<Subject 2>"))
    assert "teenage boy" in boy and "<Picture 2>" in boy and "<Picture 1>" not in boy
    assert "wolf cub" in wolf and "<Picture 1>" in wolf and "<Picture 2>" not in wolf
    scene = next(line for line in defs_order if line.startswith("<Scene 1>"))
    assert "<Picture 3>" in scene and "stone cave" in scene
    assert len([ln for ln in defs_order if ln.startswith("<Subject ")]) == 2  # no duplicated subject definitions


def test_ref2va_official_structure_with_studio_refs_and_scene_ref():
    """Shot 1 of the real project: 2 character figurine refs + 1 cave ref; scene card in the scene."""
    from app.services.h3_prompt import build_h3_prompt

    boy_desc = (
        "A cute plush-style cave boy figurine sits on a dark base against a solid black background. "
        "Visible subjects: Cream fuzzy plush cave boy with messy dark brown wool hair, white bone hairpin, black bead eyes, "
        "green eyes, tiny smile, and jagged tan hide wrap with dark spots tied by rope; Chunky reddish-brown textured wooden "
        "club held upright by the blended cream right arm. "
        "Setting: Isolated studio void with a completely solid black background; the figurine rests on a flat matte dark "
        "charcoal-gray oval base centered in the frame. Lighting: Soft, even front studio lighting with gentle warm highlights. "
        "Visual style: 3D digital render of a stylized chibi plush toy."
    )
    wolf_desc = (
        "A needle-felted gray-and-cream fox-like cub sits facing the camera on a plain beige surface. "
        "Visible subjects: Small needle-felted gray fox-like cub figurine with fuzzy wool fur, pink-lined ears, black bead eyes. "
        "Setting: Plain seamless warm beige studio backdrop and floor. Lighting: Soft even studio lighting. "
        "Visual style: 3D digital render of a stylized chibi plush toy."
    )
    cave_desc = (
        "An empty natural stone cave at night with a small campfire in a ring of stones and dry straw beside it; "
        "rain falls outside the cave opening. Visible subjects: A small campfire with orange-yellow flames; "
        "A loose mound of dry golden-yellow straw beside the fire. "
        "Setting: Inside a natural cave of large smooth rounded stone walls with an overhanging ceiling; through the right "
        "opening dark foliage, wet rocks and heavy rain are visible. Lighting: night, dim warm orange firelight and cool blue moonlight."
    )
    refs = [
        {"role": "reference", "summary": "A plush cave boy figurine on a black studio background.",
         "subjects": ["Cream fuzzy plush cave boy with messy dark brown wool hair and white bone hairpin",
                      "Chunky reddish-brown textured wooden club held upright by the blended cream right arm"],
         "scene": "Isolated studio void with a completely solid black background",
         "lighting": "Soft, even front studio lighting with gentle warm highlights",
         "style": "3D digital render of a stylized chibi plush toy", "description_en": boy_desc},
        {"role": "reference", "summary": "A needle-felted gray wolf cub on a plain beige studio surface.",
         "subjects": ["Small needle-felted gray fox-like cub figurine with fuzzy wool fur and pink-lined ears"],
         "scene": "Plain seamless warm beige studio backdrop and floor",
         "lighting": "Soft even studio lighting", "style": "3D digital render of a stylized chibi plush toy",
         "description_en": wolf_desc},
        {"role": "reference", "summary": "An empty natural stone cave at night with a campfire and dry straw.",
         "subjects": ["A small campfire with orange-yellow flames", "A loose mound of dry golden-yellow straw beside the fire"],
         "scene": "Inside a natural cave of large smooth rounded stone walls with an overhanging ceiling",
         "lighting": "night, dim warm orange firelight and cool blue moonlight",
         "description_en": cave_desc},
    ]
    visual = (
        "Medium eye-level shot with a slow dolly-in inside a natural stone cave at night. A small young cave boy with messy "
        "dark brown hair tied with a white bone hairpin sits cross-legged by a low fire, both hands rubbing his belly. His hands "
        "suddenly freeze, shoulders stiffen, palms clamp over his stomach, head swivels left and right, eyebrows raised in alarm; "
        "one finger pokes his belly, brows knit, then both arms hug his knees and his forehead drops onto them. In the right rear, "
        "a knee-high wolf pup with soft grey fur lifts its head, shakes its ears, licks its lips and rests its chin on its forepaws. "
        "Warm orange firelight flickers on rough rock walls, rain falls in strands behind."
    )
    scene = (
        "natural stone cave interior, rain falling in strands at the cave mouth in the right rear, a low fire in a ring of stones, "
        "a dry hay pile on the right, rough rock walls, night, dim warm orange firelight flickering on rock walls, cool blue rainy "
        "moonlight leaking from the cave mouth"
    )
    text = build_h3_prompt(
        visual_en=visual,
        characters_en=[
            "a knee-high wolf pup, soft grey fur, cream muzzle and belly, pink inner ears, round black dot eyes",
            "a small young cave boy, messy dark brown hair tied with a white bone hairpin, rough brown animal-hide tunic",
        ],
        scene_en=scene, shot_size="medium", camera_angle="eye_level", camera_motion="dolly_in",
        mode="ref2va", refs_vision=refs,
    )
    order = ["subject_definitions:", "summary:", "retention_analysis:", "detailed_description:", "overall_soundscape:", "non_diegetic_music: N/A"]
    positions = [text.index(name) for name in order]
    assert positions == sorted(positions), text
    assert "[reference generation]" in text
    assert not CJK.search(text)
    defs = text.split("subject_definitions:\n", 1)[1].split("\n\nsummary:", 1)[0].splitlines()
    assert sum(1 for line in defs if " is the character shown in " in line) == 2
    assert any(line.startswith("<Subject 1> is the character shown in <Picture 2>:") and "wolf pup" in line for line in defs)
    assert any(line.startswith("<Subject 2> is the character shown in <Picture 1>:") and "cave boy" in line for line in defs)
    assert any(line.startswith("<Subject 3> is the visible content shown in <Picture 1>:") and "wooden club" in line for line in defs)
    assert any(line.startswith("<Scene 1> is the setting shown in <Picture 3>:") for line in defs)
    # Campfire / straw belong to the scene reference, not to character definitions
    assert not any("campfire" in line.lower() and line.startswith("<Subject") for line in defs)
    assert "studio" not in text.lower() and "black background" not in text.lower() and "backdrop" not in text.lower()
    retention = text.split("retention_analysis:\n", 1)[1].split("\n\ndetailed_description:", 1)[0]
    content_line = next(line for line in retention.splitlines() if line.startswith("<Subject 3>"))
    assert "shape, color, material" in content_line and "face, identity, hair" not in content_line
    detailed = text.split("detailed_description:\n", 1)[1].split("\n\noverall_soundscape:", 1)[0]
    style_before = detailed.split("[Shot 1]", 1)[0].strip()
    assert 1 <= len([s for s in re.split(r"(?<=[.!?])\s+", style_before) if s]) <= 2
    assert 350 <= len(detailed.split()) <= 500
    assert "Visible subjects:" not in text and "<Picture 1> shows" not in text  # raw vision captions are not dumped
    assert "<Subject 1>" in detailed and "<Subject 2>" in detailed and "<Scene 1>" in detailed
    assert "The camera pushes in with small amplitude at slow speed toward the subject." in detailed
    soundscape = text.split("overall_soundscape: ", 1)[1].split("\n", 1)[0]
    assert "rain" in soundscape.lower() and "fire" in soundscape.lower()
    assert text.rstrip().endswith("non_diegetic_music: N/A")


def test_studio_backdrop_reference_does_not_fill_scene_card(client, monkeypatch):
    import app.main as main_mod
    from app.db.models import Character, Scene
    from app.services import image_vision

    studio_reply = json.dumps({
        "summary": "A plush cave boy figurine sits against a solid black background.",
        "subjects": ["a small plush cave boy figurine with messy brown wool hair and a tan hide wrap"],
        "scene": "Isolated studio void with a completely solid black background",
        "lighting": "Soft, even front studio lighting with gentle warm highlights",
        "camera": "front view", "action": "standing", "style": "3D digital render of a stylized chibi plush toy",
        "text_in_image": "",
    }, ensure_ascii=False)
    fake = FakeVisionProvider([studio_reply])
    monkeypatch.setattr(image_vision, "_default_provider", lambda: fake)
    pid, shot = _make_shot(client)
    cid, sid = _attach_blank_cards(pid, shot["id"])
    _upload(client, shot["id"], "boy.png", "reference")
    r = client.post(f"/api/v1/shots/{shot['id']}/reference-images/analyze", json={}).json()
    assert r["analyzed"] == 1
    with main_mod.SessionLocal() as db:
        c = db.get(Character, cid)
        s = db.get(Scene, sid)
        assert "plush cave boy" in (c.appearance or {}).get("en", "")
        # Studio backdrop / studio lighting from a character-sheet photo must not fill the scene card
        assert "en" not in (s.environment or {}) and "en" not in (s.lighting or {})
    prompt = client.get(f"/api/v1/shots/{shot['id']}/compiled-prompt?engine=tela").json()["prompt"]
    assert "studio" not in prompt.lower() and "black background" not in prompt.lower()


def test_legacy_adapter_lines_are_stripped_from_saved_notes():
    from types import SimpleNamespace

    from app.services.model_registry import english_visual_of

    notes = (
        "Medium shot of a boy spinning in the rain, his coat flaring as he turns.\n"
        "Keep character appearance consistent: a young boy in a red coat.\n"
        "Setting: a rainy neon street at night."
    )
    visual = english_visual_of(SimpleNamespace(director_notes=notes))
    assert visual == "Medium shot of a boy spinning in the rain, his coat flaring as he turns."
    assert "Keep character" not in visual and "Setting:" not in visual


def test_saved_h3_template_in_director_notes_is_not_nested():
    from types import SimpleNamespace

    from app.services.h3_prompt import build_h3_prompt
    from app.services.model_registry import clean_h3_template_text, english_visual_of

    tpl = build_h3_prompt(
        visual_en="A woman spins slowly under neon lights in the rain.",
        characters_en=["a woman in a red wool coat"], scene_en="a wet neon street",
        shot_size="medium", camera_angle="eye_level", camera_motion="dolly_in", mode="t2va",
    )
    shot = SimpleNamespace(action="女孩在雨中旋转", director_notes=tpl)
    visual = english_visual_of(shot)
    assert visual and "integrated_multimodal_description" not in visual
    assert "overall_soundscape" not in visual and "The camera pushes in" not in visual
    assert "A woman spins slowly under neon lights in the rain" in visual

    refs = [{
        "role": "reference", "summary": "A woman in a red coat on a rainy neon street.",
        "subjects": ["a young woman with long chestnut hair in a red wool coat"],
        "description_en": "A woman in a red coat on a rainy neon street. Visible subjects: a young woman with long chestnut hair in a red wool coat.",
    }]
    tpl_ref = build_h3_prompt(
        visual_en="A woman turns under a transparent umbrella in a rainy neon street.",
        characters_en=["a woman in a red wool coat"], scene_en="a wet neon street",
        shot_size="medium", camera_angle="eye_level", camera_motion="dolly_in", mode="ref2va", refs_vision=refs,
    )
    visual_ref = english_visual_of(SimpleNamespace(action="", director_notes=tpl_ref))
    assert visual_ref and "subject_definitions" not in visual_ref and "retention_analysis" not in visual_ref
    assert "A woman turns under a transparent umbrella in a rainy neon street" in visual_ref
    # Non-template text is returned untouched
    assert clean_h3_template_text("Plain notes about a quiet street.") == "Plain notes about a quiet street."


def test_model_adapters_follow_official_guides_with_vision(client, monkeypatch):
    from app.adapters.video_models import (
        GeminiOmniFlashAdapter,
        Kling30Adapter,
        LtxLocalAdapter,
        MiniMaxH3LocalAdapter,
        RunwayGen45Adapter,
        Seedance20Adapter,
    )

    vision_entry = {
        "role": "reference", "summary": "A woman in a red coat on a rainy neon street.",
        "subjects": ["a young woman in a red wool coat"], "scene": "a wet city street with glowing neon signs",
        "lighting": "cold blue neon at night", "style": "cinematic photorealistic film still",
        "description_en": "A woman in a red coat on a rainy neon street. Visible subjects: a young woman with long chestnut hair, wearing a red wool coat. Setting: a wet city street with glowing neon signs. Lighting: cold blue neon at night.",
    }
    first_entry = dict(vision_entry, role="first_frame")
    ctx = {
        "shot_size": "medium", "camera_angle": "eye_level", "camera_motion": "dolly_in",
        "action": "女孩在雨中撑伞旋转", "narrative_purpose": "", "director_notes": "",
        "duration_ms": 4000, "aspect_ratio": "16:9", "scene_name": "",
        "character_names": [],
        "base_required_assets": [
            {"type": "shot_reference_image", "role": "first_frame", "name": "first.png"},
            {"type": "shot_reference_image", "role": "reference", "name": "hero.png"},
        ],
        "visual_en": "Medium shot at eye level: the woman spins slowly with her umbrella in the rain.",
        "characters_en": ["a young woman with long chestnut hair, wearing a red wool coat"],
        "scene_en": "a wet city street with glowing neon signs",
        "asset_warnings": [], "reference_roles": ["first_frame", "reference"],
        "reference_vision": [first_entry, vision_entry],
        "first_frame_en": first_entry["description_en"], "last_frame_en": "",
        "vision_visual_en": "A woman in a red coat on a rainy neon street.",
    }
    caps = {"capabilities": {"native_audio": True}, "constraints": {"fps": 24}}

    gemini = GeminiOmniFlashAdapter().compile(ctx, caps)["positive_prompt"]
    assert not CJK.search(gemini)
    assert "Use the provided first-frame image as the exact opening frame of the video" in gemini
    assert "Use reference image 1 as the visual reference" in gemini
    assert "<FIRST_FRAME>" not in gemini and "red wool coat" in gemini

    seedance = Seedance20Adapter().compile(ctx, caps)["positive_prompt"]
    assert not CJK.search(seedance)
    assert "Subject binding:" in seedance and "<Subject 1>" in seedance
    assert "Shot 1: Medium shot, slow dolly-in push." in seedance
    assert "The first frame shows" in seedance and "Reference image 1 shows" in seedance
    assert "Quality and style:" in seedance and "Constraints: no subtitles, no captions, no watermark, no logo" in seedance
    assert "red wool coat" in seedance and "rain-streaked" not in seedance

    runway = RunwayGen45Adapter().compile(ctx, caps)["positive_prompt"]
    assert runway.startswith("Slow dolly-in push:") and len(runway) <= 1000 and not CJK.search(runway)
    assert "As the shot progresses" in runway

    kling = Kling30Adapter().compile(ctx, caps)["positive_prompt"]
    assert not CJK.search(kling)
    assert "Camera movement: slow dolly-in push." in kling and "Style: cinematic, photorealistic" in kling
    assert kling.index("The first frame shows") < kling.index("Camera movement:")

    ltx = LtxLocalAdapter("ltx-2.5", "ltx-2.5-local-v1").compile(ctx, caps)
    assert not CJK.search(ltx["positive_prompt"]) and ltx["negative_prompt"]
    assert "\n" not in ltx["positive_prompt"] and len(ltx["positive_prompt"].split()) <= 220

    h3 = MiniMaxH3LocalAdapter("minimax_tela", "minimax-h3-tela", "minimax-h3-tela-v1").compile(ctx, caps)["positive_prompt"]
    assert not CJK.search(h3)
    assert h3.startswith("For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\nintegrated_multimodal_description:")
    assert "overall_soundscape:" in h3 and "non_diegetic_music: N/A" in h3
    assert "red wool coat" in h3

    # Reference-only shot -> Ref2VA six-section template
    ctx_ref = dict(ctx, reference_roles=["reference"], reference_vision=[vision_entry], first_frame_en="",
                   base_required_assets=[{"type": "shot_reference_image", "role": "reference", "name": "hero.png"}])
    h3_ref = MiniMaxH3LocalAdapter("minimax_tela", "minimax-h3-tela", "minimax-h3-tela-v1").compile(ctx_ref, caps)["positive_prompt"]
    assert h3_ref.startswith("subject_definitions:\n") and "detailed_description:" in h3_ref and "[reference generation]" in h3_ref
