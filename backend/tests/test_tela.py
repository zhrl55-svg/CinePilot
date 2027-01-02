"""End-to-end tests for the local tela (MiniMax-H3) connector using an in-process mock tela server.

Never touches a real tela instance, GPU or paid API.
"""
import threading
import time
import uuid
from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI, Header
from fastapi.responses import JSONResponse, Response

FAKE_MP4 = b"\x00\x00\x00\x18ftypmp42" + b"t" * 256
TEST_KEY = "tela-test-key"


def build_mock_tela_app(record: dict) -> FastAPI:
    app = FastAPI()
    record.setdefault("submitted", [])
    record.setdefault("deleted", [])
    record.setdefault("jobs", {})
    record.setdefault("require_key", TEST_KEY)

    def _auth(authorization: str | None) -> bool:
        key = record["require_key"]
        if not key:
            return True
        return authorization == f"Bearer {key}"

    @app.get("/health")
    def health():
        return {
            "ok": True, "ready": True, "status": "ok", "version": "0.5.26-mock", "gpu": "Mock RTX 3060",
            "vram_loaded": record.get("vram_loaded", False), "vram_free_mb": 11253, "vram_total_mb": 12287,
            "jobs_in_progress": 0, "jobs_queued": 0, "renders": len(record["submitted"]),
            "idle_unload_seconds": 900,
        }

    @app.get("/v1/models")
    def models(authorization: str | None = Header(default=None)):
        if not _auth(authorization):
            return JSONResponse({"error": {"code": "invalid_api_key", "message": "Unauthorized"}}, status_code=401)
        return {"object": "list", "data": [
            {"id": "minimax-h3-fl2va-int4.safetensors", "format": "INT4"},
            {"id": "minimax-h3-ref2va-int4.safetensors", "format": "INT4"},
        ]}

    @app.post("/v1/videos", status_code=202)
    def create_video(body: dict, authorization: str | None = Header(default=None)):
        if not _auth(authorization):
            return JSONResponse({"error": {"code": "invalid_api_key", "message": "Unauthorized"}}, status_code=401)
        vid = "vid_" + uuid.uuid4().hex[:10]
        record["submitted"].append(body)
        record["jobs"][vid] = {"body": body, "polls": 0}
        return {"id": vid, "status": "queued", "progress": 0}

    @app.get("/v1/videos/{vid}")
    def get_video(vid: str, authorization: str | None = Header(default=None)):
        if not _auth(authorization):
            return JSONResponse({"error": {"code": "invalid_api_key", "message": "Unauthorized"}}, status_code=401)
        j = record["jobs"].get(vid)
        if not j:
            return JSONResponse({"error": {"code": "not_found", "message": "no such video"}}, status_code=404)
        j["polls"] += 1
        if record.get("force_failed"):
            return {"id": vid, "status": "failed", "progress": 5, "error": {"code": "server_error", "message": "mock render failed"}}
        if j["polls"] < record.get("polls_before_done", 2):
            return {"id": vid, "status": "in_progress", "progress": 40}
        return {"id": vid, "status": "completed", "progress": 100, "seconds": "3"}

    @app.get("/v1/videos/{vid}/content")
    def content(vid: str, authorization: str | None = Header(default=None)):
        if not _auth(authorization):
            return JSONResponse({"error": {"code": "invalid_api_key", "message": "Unauthorized"}}, status_code=401)
        return Response(content=FAKE_MP4, media_type="video/mp4")

    @app.delete("/v1/videos/{vid}")
    def delete_video(vid: str, authorization: str | None = Header(default=None)):
        if not _auth(authorization):
            return JSONResponse({"error": {"code": "invalid_api_key", "message": "Unauthorized"}}, status_code=401)
        record["deleted"].append(vid)
        record["jobs"].pop(vid, None)
        return {"ok": True}

    @app.post("/free")
    def free(authorization: str | None = Header(default=None)):
        if not _auth(authorization):
            return JSONResponse({"error": {"code": "invalid_api_key", "message": "Unauthorized"}}, status_code=401)
        record["vram_loaded"] = False
        return {"ok": True}

    return app


@pytest.fixture()
def mock_tela_server():
    record: dict = {}
    app = build_mock_tela_app(record)
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started and server.servers:
            port = server.servers[0].sockets[0].getsockname()[1]
            break
        time.sleep(0.02)
    else:
        raise RuntimeError("Mock tela server failed to start")
    yield f"http://127.0.0.1:{port}", record
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture()
def tela_env(monkeypatch, tmp_path, mock_tela_server):
    from app.settings import settings
    base_url, record = mock_tela_server
    monkeypatch.setattr(settings, "tela_base_url", base_url)
    monkeypatch.setattr(settings, "tela_api_key", TEST_KEY)
    monkeypatch.setattr(settings, "tela_output_dir", str(tmp_path / "tela_out"))
    monkeypatch.setattr(settings, "tela_auto_start", False)
    return base_url, record


def _make_shot(client, duration_ms=3000, action="女主站在雨后的霓虹街头抬头望天", aspect="16:9"):
    pid = client.post("/api/v1/projects", json={"name": "tela 测试 MV", "aspect_ratio": aspect}).json()["id"]
    shot = client.post(f"/api/v1/projects/{pid}/shots", json={
        "order_index": 0, "start_ms": 0, "duration_ms": duration_ms, "action": action,
        "shot_size": "medium", "camera_angle": "eye_level", "camera_motion": "slow push in",
        "director_notes": "A cinematic medium shot of a woman looking up at the neon-lit street at night.",
    }).json()
    return pid, shot


def test_tela_status_offline_online_and_model_seed(client, tela_env):
    base_url, record = tela_env
    off = client.get("/api/v1/tela/status?tela_base_url=http://127.0.0.1:59998").json()
    assert off["online"] is False and "message" in off and "paths" in off
    on = client.get(f"/api/v1/tela/status?tela_base_url={base_url}").json()
    assert on["online"] is True and on["ready"] is True and on["gpu"] == "Mock RTX 3060"
    assert "minimax-h3-fl2va-int4.safetensors" in on["models"]
    assert on["vram_loaded"] is False

    mvs = client.get("/api/v1/model-versions").json()["items"]
    tela_mv = next(m for m in mvs if m["model_key"] == "minimax-h3-tela")
    assert tela_mv["provider"] == "minimax_tela" and tela_mv["support_level"] == "local_generation"
    assert tela_mv["constraints"]["tested_frames"] == [73]
    ev = client.get(f"/api/v1/model-versions/{tela_mv['id']}/evidence").json()["items"]
    assert len(ev) >= 5
    # existing ComfyUI minimax-h3 seed must still be present and first
    assert any(m["provider"] == "minimax_local" and m["model_key"] == "minimax-h3" for m in mvs)


def test_tela_preflight_submit_poll_download(client, tela_env, monkeypatch):
    base_url, record = tela_env
    from app.settings import settings
    monkeypatch.setattr(settings, "tela_base_url", base_url)
    pid, shot = _make_shot(client, duration_ms=3000)

    # Preflight: valid request, service online, model present -> ok; 3s -> 73 frames
    pf = client.post("/api/v1/tela/preflight", json={"shot_id": shot["id"], "overrides": {}}).json()
    assert pf["ok"] is True, pf
    assert pf["computed_frames"] == 73 and pf["mode"] == "t2va"
    assert pf["request_preview"]["size"] == "1312x736"
    # T2VA uses the official three-field H3 structure (no subject_definitions / detailed_description)
    assert "integrated_multimodal_description:" in pf["compiled_prompt_text"]
    assert "overall_soundscape:" in pf["compiled_prompt_text"]
    assert "non_diegetic_music:" in pf["compiled_prompt_text"]
    assert "subject_definitions:" not in pf["compiled_prompt_text"]
    assert record["submitted"] == []  # preflight never submits

    # Submit without explicit GPU confirmation must be rejected
    no = client.post("/api/v1/tela/jobs", json={"shot_id": shot["id"], "overrides": {}})
    assert no.status_code == 400 and record["submitted"] == []

    # Confirmed submit
    sub = client.post("/api/v1/tela/jobs", json={"shot_id": shot["id"], "confirm_local_gpu": True, "overrides": {}})
    assert sub.status_code == 201, sub.text
    job = sub.json()
    assert job["status"] == "running" and job["remote_video_id"].startswith("vid_") and job["mode"] == "t2va"

    sent = record["submitted"][-1]
    assert sent["model"] == "minimax-h3-fl2va-int4.safetensors"
    assert sent["options"] == ["lora=none", "lora=anyflow2_h3_t2va_33b_4step_bf16.safetensors:1.0:branch"]
    assert sent["size"] == "1312x736" and sent["frames"] == 73 and sent["audio"] == "generate"
    assert isinstance(sent["seed"], int) and sent["seed"] >= 1
    # English prompt must not contain Chinese action text
    assert not any("一" <= ch <= "龥" for ch in sent["prompt"]), sent["prompt"]
    assert "refs" not in sent

    # First poll: in_progress -> running with progress
    p1 = client.get(f"/api/v1/tela/jobs/{job['id']}").json()
    assert p1["status"] == "running" and p1["progress"] == 40

    # Second poll: completed -> downloads mp4 locally, serves it, deletes remote record
    p2 = client.get(f"/api/v1/tela/jobs/{job['id']}").json()
    assert p2["status"] == "succeeded" and p2["progress"] == 100, p2
    files = p2["result_files"]
    assert len(files) == 1 and files[0]["filename"].endswith(".mp4") and files[0]["kind"] == "video"
    local = Path(files[0]["local_path"])
    assert local.is_file() and local.read_bytes() == FAKE_MP4
    assert files[0]["download_url"] == f"/api/v1/tela/jobs/{job['id']}/files/{files[0]['filename']}"
    served = client.get(files[0]["download_url"])
    assert served.status_code == 200 and served.content == FAKE_MP4
    assert job["remote_video_id"] in record["deleted"]

    # List endpoint shows it under the project
    listed = client.get(f"/api/v1/tela/jobs?project_id={pid}").json()["items"]
    assert any(x["id"] == job["id"] and x["status"] == "succeeded" for x in listed)


def test_tela_custom_output_dir(client, tela_env, tmp_path, monkeypatch):
    base_url, record = tela_env
    from app.settings import settings
    monkeypatch.setattr(settings, "tela_base_url", base_url)
    _pid, shot = _make_shot(client, duration_ms=3000)

    # default output folder is exposed as the placeholder
    default = client.get("/api/v1/tela/output-dir").json()["default_path"]
    assert default.replace("\\", "/").endswith("tela_out")

    # relative path must be rejected before submitting anything to tela
    bad = client.post("/api/v1/tela/jobs", json={
        "shot_id": shot["id"], "confirm_local_gpu": True, "overrides": {}, "output_dir": "relative/out",
    })
    assert bad.status_code == 400 and record["submitted"] == []

    # custom absolute folder: directory is created and the downloaded mp4 lands directly in it
    custom = tmp_path / "我的视频" / "输出"
    sub = client.post("/api/v1/tela/jobs", json={
        "shot_id": shot["id"], "confirm_local_gpu": True, "overrides": {}, "output_dir": str(custom),
    })
    assert sub.status_code == 201, sub.text
    job = sub.json()
    assert job["output_dir"] == str(custom.resolve())

    client.get(f"/api/v1/tela/jobs/{job['id']}")  # running
    done = client.get(f"/api/v1/tela/jobs/{job['id']}").json()
    assert done["status"] == "succeeded", done
    local = Path(done["result_files"][0]["local_path"])
    assert local.parent == custom.resolve() and local.read_bytes() == FAKE_MP4

    # native picker endpoint returns the folder chosen in the dialog
    monkeypatch.setattr("app.api.tela_routes.pick_output_dir_dialog", lambda: str(custom))
    picked = client.post("/api/v1/tela/pick-output-dir").json()
    assert picked["path"] == str(custom)


def test_tela_ref2va_and_validation(client, tela_env, tmp_path, monkeypatch):
    base_url, record = tela_env
    from app.settings import settings
    monkeypatch.setattr(settings, "tela_base_url", base_url)
    pid, shot = _make_shot(client, duration_ms=5000, aspect="9:16")

    # 5s on 9:16 -> 124 frames, 736x1312
    pf = client.post("/api/v1/tela/preflight", json={"shot_id": shot["id"], "overrides": {}}).json()
    assert pf["ok"] is True and pf["computed_frames"] == 124
    assert pf["request_preview"]["size"] == "736x1312"

    # Ref2VA without refs -> validation error (preflight ok False, submit 422)
    bad = client.post("/api/v1/tela/preflight", json={"shot_id": shot["id"], "overrides": {"mode": "ref2va"}}).json()
    assert bad["ok"] is False
    r_bad = client.post("/api/v1/tela/jobs", json={"shot_id": shot["id"], "confirm_local_gpu": True, "overrides": {"mode": "ref2va"}})
    assert r_bad.status_code == 422 and r_bad.json()["error"]["code"] == "TELA_REF_REQUIRED"

    # Missing ref file -> 422 TELA_REF_NOT_FOUND
    r_missing = client.post("/api/v1/tela/jobs", json={
        "shot_id": shot["id"], "confirm_local_gpu": True,
        "overrides": {"mode": "ref2va", "refs": [str(tmp_path / "nope.png")]},
    })
    assert r_missing.status_code == 422 and r_missing.json()["error"]["code"] == "TELA_REF_NOT_FOUND"

    # Valid ref image -> Ref2VA model + Ref2VA LoRA + refs with :0.92mp
    ref = tmp_path / "face.png"
    ref.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    ok_pf = client.post("/api/v1/tela/preflight", json={
        "shot_id": shot["id"], "overrides": {"mode": "ref2va", "refs": [str(ref)], "seed": 1489, "audio": "generate"},
    }).json()
    assert ok_pf["ok"] is True, ok_pf
    sub = client.post("/api/v1/tela/jobs", json={
        "shot_id": shot["id"], "confirm_local_gpu": True,
        "overrides": {"mode": "ref2va", "refs": [str(ref)], "seed": 1489, "audio": "generate"},
    })
    assert sub.status_code == 201, sub.text
    sent = record["submitted"][-1]
    assert sent["model"] == "minimax-h3-ref2va-int4.safetensors"
    assert sent["options"] == ["lora=none", "lora=anyflow2_h3_ref2va_33b_4step_bf16.safetensors:1.0:branch"]
    assert len(sent["refs"]) == 1 and sent["refs"][0].endswith(".png:0.92mp")
    assert sent["frames"] == 124 and sent["seed"] == 1489

    # Invalid frames (22 -> mux failure zone; 100 -> not on 17k+5 grid) and invalid size (not multiple of 32)
    for bad_frames in (22, 100):
        r = client.post("/api/v1/tela/jobs", json={"shot_id": shot["id"], "confirm_local_gpu": True, "overrides": {"frames": bad_frames}})
        assert r.status_code == 422 and r.json()["error"]["code"] == "TELA_INVALID_FRAMES"
    r_size = client.post("/api/v1/tela/jobs", json={"shot_id": shot["id"], "confirm_local_gpu": True, "overrides": {"size": "1280x720"}})
    assert r_size.status_code == 422 and r_size.json()["error"]["code"] == "TELA_INVALID_SIZE"

    # Explicit prompt override passes through verbatim
    sub2 = client.post("/api/v1/tela/jobs", json={
        "shot_id": shot["id"], "confirm_local_gpu": True, "overrides": {"prompt": "custom literal prompt", "use_h3_template": False},
    })
    assert sub2.status_code == 201
    assert record["submitted"][-1]["prompt"] == "custom literal prompt"


def test_tela_short_shot_auto_bumps_frames_and_failure_cancel(client, tela_env, monkeypatch):
    base_url, record = tela_env
    from app.settings import settings
    monkeypatch.setattr(settings, "tela_base_url", base_url)
    pid, shot = _make_shot(client, duration_ms=1500)
    pf = client.post("/api/v1/tela/preflight", json={"shot_id": shot["id"], "overrides": {}}).json()
    assert pf["ok"] is True and pf["computed_frames"] == 73
    assert any("73" in w for w in pf["warnings"])

    # Remote failure maps to job.status=failed with error message
    record["force_failed"] = True
    job = client.post("/api/v1/tela/jobs", json={"shot_id": shot["id"], "confirm_local_gpu": True, "overrides": {}}).json()
    polled = client.get(f"/api/v1/tela/jobs/{job['id']}").json()
    assert polled["status"] == "failed" and "mock render failed" in (polled["error_message"] or "")
    record["force_failed"] = False

    # Cancel stops tracking and best-effort deletes the remote job
    job2 = client.post("/api/v1/tela/jobs", json={"shot_id": shot["id"], "confirm_local_gpu": True, "overrides": {}}).json()
    c = client.post(f"/api/v1/tela/jobs/{job2['id']}/cancel").json()
    assert c["status"] == "cancelled" and job2["remote_video_id"] in record["deleted"]


def test_tela_offline_submit_returns_503(client, monkeypatch):
    from app.settings import settings
    monkeypatch.setattr(settings, "tela_base_url", "http://127.0.0.1:59997")
    monkeypatch.setattr(settings, "tela_auto_start", False)
    monkeypatch.setattr(settings, "tela_api_key", "x")
    pid, shot = _make_shot(client, duration_ms=3000)
    r = client.post("/api/v1/tela/jobs", json={"shot_id": shot["id"], "confirm_local_gpu": True, "overrides": {}})
    assert r.status_code == 503 and r.json()["error"]["code"] == "TELA_OFFLINE"


def test_tela_background_process_ownership_guards(monkeypatch):
    from app.services import tela as ts

    class FakeProc:
        def __init__(self, pid):
            self.pid = pid
            self.returncode = None
            self.terminated = False

        def poll(self):
            return self.returncode

        def terminate(self):
            self.terminated = True
            self.returncode = -15

        def wait(self, timeout=None):
            return self.returncode

        def kill(self):
            self.returncode = -9

    fake_p = FakeProc(515151)
    with ts._LOCK:
        ts._MANAGED[515151] = {"pid": 515151, "base_url": "http://127.0.0.1:18199", "process": fake_p, "log_path": "x.log", "command": [], "started_at": "2026-12-30"}
    try:
        with pytest.raises(Exception) as ei:
            ts.stop_background(pid=999999)
        assert "999999" in str(ei.value) and fake_p.terminated is False
        res_other = ts.stop_background(base_url="http://127.0.0.1:9998")
        assert res_other["stopped_pids"] == [] and fake_p.terminated is False
        res = ts.stop_background(base_url="http://127.0.0.1:18199")
        assert res["stopped_pids"] == [515151] and fake_p.terminated is True
        assert ts.managed_status()["managed_running"] is False
    finally:
        with ts._LOCK:
            ts._MANAGED.pop(515151, None)


def test_tela_prompt_pure_english_and_diverse_camera(monkeypatch):
    from types import SimpleNamespace

    from app.services.model_registry import english_visual_of
    from app.services.tela import compile_h3_prompt

    # Notes starting with aspect ratio "9:16" must be recognized as English visual prompt
    shot = SimpleNamespace(
        action="月夜浅滩，石石蹲水边双手悬水，屏息", narrative_purpose="铺垫紧张",
        director_notes="9:16 vertical, medium shot at low angle. The teenage boy crouches at the moonlit shallows, shoulders tense, hands hovering over rippling silver water, eyes wide with concentration, eyebrows furrowed.",
        shot_size="medium", camera_angle="low_angle", camera_motion="dolly_in",
    )
    char = SimpleNamespace(name="石石", description="少年小原始人", appearance={"en": "teenage boy with messy dark hair"}, wardrobe={"en": "rough animal hide tunic"})
    scene = SimpleNamespace(name="月夜浅滩", location="河边浅滩", description="月夜", environment={"en": "moonlit shallow riverbank"}, lighting={"en": "cool silver moonlight"})
    txt = compile_h3_prompt(shot, None, [char], scene, {})
    assert english_visual_of(shot) != ""
    assert not any("一" <= ch <= "龥" for ch in txt), txt
    # Official T2VA three-field template, natural-English camera motion (type + amplitude + speed)
    assert txt.startswith("integrated_multimodal_description:")
    assert "overall_soundscape:" in txt and "non_diegetic_music: N/A" in txt
    assert "subject_definitions:" not in txt and "detailed_description:" not in txt
    assert "from a low angle looking up at the subject" in txt
    assert "The camera pushes in with small amplitude at slow speed toward the subject." in txt
    assert "teenage boy with messy dark hair" in txt and "moonlit shallow riverbank" in txt

    # Card without English descriptions must never fall back to Chinese names/desc
    char_cn = SimpleNamespace(name="灰灰", description="小狼崽", appearance={}, wardrobe={})
    scene_cn = SimpleNamespace(name="火堆旁", location="石洞", description="夜晚", environment={}, lighting={})
    txt2 = compile_h3_prompt(shot, None, [char_cn], scene_cn, {})
    assert not any("一" <= ch <= "龥" for ch in txt2), txt2
