from unittest.mock import patch

import pytest


def test_stale_detection_marks_video_outdated_when_shot_edited(client, tmp_path):
    pid = client.post("/api/v1/projects", json={"name": "过期检测测试"}).json()["id"]
    shot = client.post(f"/api/v1/projects/{pid}/shots", json={
        "order_index": 0, "start_ms": 0, "duration_ms": 3000,
        "action": "清晨草原", "director_notes": "Morning grassland golden light",
    }).json()

    video_file = tmp_path / "clip.mp4"
    video_file.write_bytes(b"fake-mp4-bytes")

    import app.main as main_mod
    from app.db.models import TelaJob
    from app.services.mv_render import compute_shot_fingerprint

    with main_mod.SessionLocal() as db:
        fp = compute_shot_fingerprint(db, shot["id"])
        j = TelaJob(
            project_id=pid, shot_id=shot["id"], mode="t2va", status="succeeded",
            remote_video_id="vid_1", compiled_prompt_text="Morning grassland golden light",
            shot_fingerprint=fp,
            result_files=[{"filename": "clip.mp4", "local_path": str(video_file), "download_url": "/api/v1/tela/jobs/x/files/clip.mp4"}],
        )
        db.add(j)
        db.commit()
        db.refresh(j)
        jid = j.id

    # Fresh right after creation
    media = client.get(f"/api/v1/projects/{pid}/shot-media").json()
    assert media["ready_count"] == 1 and media["stale_count"] == 0
    assert media["items"][0]["status"] == "ready" and media["items"][0]["video"]["stale"] is False
    assert media["items"][0]["video"]["download_url"]

    # Edit shot visual prompt (director_notes)
    cur = client.get(f"/api/v1/projects/{pid}/shots").json()[0]
    r = client.patch(f"/api/v1/shots/{shot['id']}", json={"expected_version": cur["version"], "changes": {"director_notes": "Sunset crimson sky over river"}})
    assert r.status_code == 200

    media2 = client.get(f"/api/v1/projects/{pid}/shot-media").json()
    assert media2["ready_count"] == 0 and media2["stale_count"] == 1
    assert media2["items"][0]["status"] == "stale" and media2["items"][0]["video"]["stale"] is True

    plan = client.get(f"/api/v1/projects/{pid}/mv/plan").json()
    assert plan["stale_count"] == 1 and plan["items"][0]["stale"] is True

    # Legacy row with NULL fingerprint is never flagged stale
    with main_mod.SessionLocal() as db:
        row = db.get(TelaJob, jid)
        row.shot_fingerprint = None
        db.commit()
    media3 = client.get(f"/api/v1/projects/{pid}/shot-media").json()
    assert media3["stale_count"] == 0 and media3["items"][0]["video"]["fingerprint_known"] is False


def test_gpu_coordinator_prep_frees_other_engine_when_idle_and_blocks_when_busy():
    from app.services import gpu_coordinator as gc

    # Case A: ComfyUI online and idle -> tela prep calls ComfyUI /free
    fake_comfy = {
        "online": True, "base_url": "http://127.0.0.1:8188", "vram_loaded": True,
        "jobs_in_progress": 0, "jobs_queued": 0, "busy": False,
    }
    with patch.object(gc, "_probe_comfy", return_value=fake_comfy), patch.object(gc, "_free_comfy", return_value=(True, "freed")) as mock_free:
        notes = gc.prepare_engine_for_job("tela")
        mock_free.assert_called_once()
        assert notes

    # Case B: ComfyUI busy -> raises 409 GPU_ENGINE_BUSY so weights never collide
    busy_comfy = dict(fake_comfy, jobs_in_progress=1, busy=True)
    with patch.object(gc, "_probe_comfy", return_value=busy_comfy):
        with pytest.raises(Exception) as ei:
            gc.prepare_engine_for_job("tela")
        assert getattr(ei.value, "code", None) == "GPU_ENGINE_BUSY"

    # Case C: ComfyUI offline -> does not call free, completes quickly
    with patch.object(gc, "_probe_comfy", return_value=dict(fake_comfy, online=False)), patch.object(gc, "_free_comfy") as m2:
        gc.prepare_engine_for_job("tela")
        m2.assert_not_called()

    # Case D: tela holds VRAM while submitting to ComfyUI -> frees tela
    tela_loaded = {"online": True, "base_url": "http://127.0.0.1:8765", "vram_loaded": True, "jobs_in_progress": 0, "jobs_queued": 0}
    with patch.object(gc, "_probe_tela", return_value=tela_loaded), patch.object(gc, "_free_tela", return_value=(True, "freed")) as mt:
        gc.prepare_engine_for_job("comfyui")
        mt.assert_called_once()


def test_gpu_status_and_free_routes(client):
    r = client.get("/api/v1/gpu/status")
    assert r.status_code == 200 and "tela" in r.json() and "comfyui" in r.json()
    bad = client.post("/api/v1/gpu/free", json={"engine": "unknown"})
    assert bad.status_code == 422
    ok = client.post("/api/v1/gpu/free", json={"engine": "all"})
    assert ok.status_code == 200 and len(ok.json()["actions"]) == 2
