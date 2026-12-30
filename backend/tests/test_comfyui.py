"""End-to-end tests for ComfyUI local connector using an in-process mock ComfyUI server.

Never touches a real ComfyUI instance and never spends money or GPU cycles.
"""
import threading
import uuid

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.responses import Response

# Minimal 1x1 valid PNG and a small dummy MP4 payload returned by mock /view
FAKE_MP4 = b"\x00\x00\x00\x18ftypmp42" + b"0" * 256


def build_mock_comfy_app(record: dict) -> FastAPI:
    app = FastAPI()
    record.setdefault("submitted", [])
    record.setdefault("interrupted", 0)

    @app.get("/system_stats")
    def sys_stats():
        return {
            "system": {"os": "win32", "comfyui_version": "0.5.0-mock", "pytorch_version": "2.6.0"},
            "devices": [{"name": "Mock RTX GPU", "vram_total": 24 * 1024**3, "vram_free": 18 * 1024**3}],
        }

    @app.get("/object_info")
    def obj_info():
        return {
            "MiniMaxH3ImageToVideo": {"input": {"required": {"prompt": ["STRING", {}], "width": ["INT", {}], "height": ["INT", {}], "length": ["INT", {}]}}},
            "CLIPTextEncode": {"input": {"required": {"text": ["STRING", {}], "clip": ["CLIP", {}]}}},
            "EmptyLTXVLatentVideo": {"input": {"required": {"width": ["INT", {}], "height": ["INT", {}], "length": ["INT", {}], "batch_size": ["INT", {}]}}},
        }

    @app.get("/queue")
    def queue():
        return {"queue_running": [[1, "running-pid"]], "queue_pending": []}

    @app.post("/prompt")
    def prompt(body: dict):
        pid = str(uuid.uuid4())
        record["submitted"].append({"prompt_id": pid, "prompt": body.get("prompt"), "client_id": body.get("client_id")})
        return {"prompt_id": pid, "number": len(record["submitted"]), "node_errors": {}}

    @app.get("/history/{prompt_id}")
    def history(prompt_id: str):
        # Simulate immediate completion with 1 video output on first history poll
        return {
            prompt_id: {
                "status": {"status_str": "success", "completed": True, "messages": []},
                "outputs": {
                    "136": {"videos": [{"filename": f"Mock_{prompt_id[:6]}.mp4", "subfolder": "", "type": "output", "format": "video/h264-mp4"}]},
                    "99": {"images": [{"filename": "preview.png", "subfolder": "", "type": "output"}]},
                },
            }
        }

    @app.post("/interrupt")
    def interrupt():
        record["interrupted"] += 1
        return {}

    @app.post("/queue")
    def q_ops(body: dict):
        record.setdefault("deleted_queue", []).extend(body.get("delete", []))
        return {}

    @app.get("/view")
    def view(filename: str):
        if filename.endswith(".png"):
            return Response(content=b"\x89PNG\r\n\x1a\n", media_type="image/png")
        return Response(content=FAKE_MP4, media_type="video/mp4")

    return app


@pytest.fixture()
def mock_comfy_server():
    record = {}
    app = build_mock_comfy_app(record)
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    # Wait for port bind
    import time
    for _ in range(100):
        if server.started and server.servers:
            port = server.servers[0].sockets[0].getsockname()[1]
            break
        time.sleep(0.02)
    else:
        raise RuntimeError("Mock ComfyUI server failed to start")
    yield f"http://127.0.0.1:{port}", record
    server.should_exit = True
    thread.join(timeout=5)


# A realistic H3 canvas-format workflow (matches real MiniMaxH3ImageToVideo widget order verified above)
H3_CANVAS_WF = {
    "last_node_id": 20,
    "nodes": [
        {"id": 1, "type": "CLIPLoader", "mode": 0, "inputs": [], "outputs": [{"name": "CLIP", "type": "CLIP", "links": [11]}], "widgets_values": ["qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", "minimax", "default"]},
        {"id": 2, "type": "VAELoader", "mode": 0, "inputs": [], "outputs": [{"name": "VAE", "type": "VAE", "links": [12]}], "widgets_values": ["minimax_h3_video_vae_fp16.safetensors"]},
        {"id": 3, "type": "MiniMaxH3ImageToVideo", "mode": 0, "inputs": [
            {"name": "clip", "type": "CLIP", "link": 11},
            {"name": "vae", "type": "VAE", "link": 12},
            {"name": "prompt", "type": "STRING", "widget": {"name": "prompt"}},
            {"name": "width", "type": "INT", "widget": {"name": "width"}},
            {"name": "height", "type": "INT", "widget": {"name": "height"}},
            {"name": "length", "type": "INT", "widget": {"name": "length"}},
            {"name": "first_frame", "type": "IMAGE", "link": None, "shape": 7},
        ], "outputs": [{"name": "positive", "type": "CONDITIONING", "links": []}, {"name": "LATENT", "type": "LATENT", "links": []}], "widgets_values": ["old prompt", 1344, 768, 124]},
        {"id": 4, "type": "RandomNoise", "mode": 0, "inputs": [], "widgets_values": [123]},
        {"id": 5, "type": "VHS_VideoCombine", "mode": 0, "inputs": [{"name": "images", "type": "IMAGE", "link": None}], "widgets_values": {"filename_prefix": "MiniMax_H3", "frame_rate": 24, "format": "video/h264-mp4"}},
    ],
    "links": [[11, 1, 0, 3, 0, "CLIP"], [12, 2, 0, 3, 1, "VAE"]],
}

CLOUD_CANVAS_WF = {
    "nodes": [
        {"id": 10, "type": "ComfyCloudMiniMaxH3TextToVideoNode", "mode": 0, "inputs": [], "widgets_values": ["cloud prompt", 5]},
    ],
    "links": [],
}


def test_canvas_conversion_slots_and_cloud_detection():
    from app.adapters.comfyui import auto_mapping, detect_cloud_risk, detect_slots, normalize_workflow

    wf, fmt = normalize_workflow(H3_CANVAS_WF)
    assert fmt == "canvas"
    node3 = wf["3"]
    assert node3["class_type"] == "MiniMaxH3ImageToVideo"
    assert node3["inputs"]["clip"] == ["1", 0]
    assert node3["inputs"]["prompt"] == "old prompt"
    assert node3["inputs"]["width"] == 1344 and node3["inputs"]["length"] == 124
    slots = detect_slots(wf)
    m = auto_mapping(slots)
    assert m["prompt"] == {"node_id": "3", "field": "prompt"}
    assert m["width"] == {"node_id": "3", "field": "width"}
    assert m["length"] == {"node_id": "3", "field": "length"}
    assert m["negative_prompt"] is None  # must not misdetect loader names as negative prompt

    cwf, _ = normalize_workflow(CLOUD_CANVAS_WF)
    assert len(detect_cloud_risk(cwf)) == 1


def test_full_comfy_workflow_via_mock_server(client, mock_comfy_server, tmp_path, monkeypatch):
    base_url, record = mock_comfy_server
    from app.settings import settings
    monkeypatch.setattr(settings, "comfyui_output_dir", str(tmp_path / "comfy_out"))

    # 1. Offline status works (no crash), online status works
    off = client.get("/api/v1/comfyui/status?comfyui_base_url=http://127.0.0.1:59999").json()
    assert off["online"] is False and "message" in off
    on = client.get(f"/api/v1/comfyui/status?comfyui_base_url={base_url}").json()
    assert on["online"] is True and on["gpus"][0]["name"] == "Mock RTX GPU" and on["queue"]["running"] == 1

    # 2. Model registry includes MiniMax H3 and LTX-2.3 with support_level=local_generation
    mvs = client.get("/api/v1/model-versions").json()["items"]
    h3_mv = next(m for m in mvs if m["model_key"] == "minimax-h3")
    ltx_mv = next(m for m in mvs if m["model_key"] == "ltx-2.3")
    assert h3_mv["support_level"] == "local_generation" and ltx_mv["support_level"] == "local_generation"
    assert client.get(f"/api/v1/model-versions/{h3_mv['id']}/evidence").json()["items"]

    # 3. Import workflow (simulating user's file) via JSON import endpoint
    imp = client.post("/api/v1/comfyui/templates/import?comfyui_base_url=" + base_url, json={
        "name": "我的 H3 画布流", "model_family": "minimax_h3", "workflow": H3_CANVAS_WF, "comfyui_base_url": base_url,
    })
    assert imp.status_code == 201, imp.text
    tpl = imp.json()["template"]
    tid = tpl["id"]
    assert tpl["source_format"] == "canvas"
    assert tpl["slot_mapping"]["prompt"] == {"node_id": "3", "field": "prompt"}

    # 4. Create project + shot
    pid = client.post("/api/v1/projects", json={"name": "Comfy 测试 MV", "aspect_ratio": "16:9"}).json()["id"]
    shot = client.post(f"/api/v1/projects/{pid}/shots", json={"order_index": 0, "start_ms": 0, "duration_ms": 5000, "action": "女主站在雨后的霓虹街头抬头望天"}).json()

    # Submission WITHOUT confirm_local_gpu must be rejected (never auto-runs GPU!)
    r_no = client.post("/api/v1/comfyui/jobs", json={"template_id": tid, "shot_id": shot["id"]})
    assert r_no.status_code == 400 and record["submitted"] == []

    # 5. Confirm and submit to mock ComfyUI
    sub = client.post("/api/v1/comfyui/jobs", json={
        "template_id": tid, "shot_id": shot["id"], "confirm_local_gpu": True,
        "overrides": {"width": 1280, "height": 720}, "comfyui_base_url": base_url,
    })
    assert sub.status_code == 201, sub.text
    job = sub.json()
    assert job["status"] == "running" and job["prompt_id"]

    # Verify prompt sent to ComfyUI has exact injected values at node 3
    sent = record["submitted"][-1]["prompt"]
    assert sent["3"]["inputs"]["prompt"] == "女主站在雨后的霓虹街头抬头望天"
    assert sent["3"]["inputs"]["width"] == 1280 and sent["3"]["inputs"]["height"] == 720
    # Length computed on 17k+5 grid for 5s @24fps = 124 frames
    assert sent["3"]["inputs"]["length"] == 124

    # 6. Poll job -> completes and downloads files locally, serving them via API
    polled = client.get(f"/api/v1/comfyui/jobs/{job['id']}?comfyui_base_url={base_url}")
    # refresh_job_status uses settings base_url unless overridden; patch get_client via settings monkeypatch for deterministic polling
    monkeypatch.setattr(settings, "comfyui_base_url", base_url)
    polled = client.get(f"/api/v1/comfyui/jobs/{job['id']}").json()
    assert polled["status"] == "succeeded", polled
    files = polled["result_files"]
    assert len(files) >= 1 and any(f["filename"].endswith(".mp4") for f in files)
    mp4 = next(f for f in files if f["filename"].endswith(".mp4"))
    from pathlib import Path
    assert Path(mp4["local_path"]).is_file() and Path(mp4["local_path"]).read_bytes() == FAKE_MP4
    served = client.get(mp4["download_url"])
    assert served.status_code == 200 and served.content == FAKE_MP4

    # 7. Cloud risk workflow: blocked with 409 unless confirm_cloud_risk=true; and never auto-confirmed
    cimp = client.post("/api/v1/comfyui/templates/import", json={"name": "云端风险模板", "workflow": CLOUD_CANVAS_WF, "comfyui_base_url": base_url})
    ctid = cimp.json()["template"]["id"]
    cr = client.post("/api/v1/comfyui/jobs", json={"template_id": ctid, "shot_id": shot["id"], "confirm_local_gpu": True, "comfyui_base_url": base_url})
    assert cr.status_code == 409 and cr.json()["error"]["code"] == "CLOUD_NODE_RISK"

    # 8. Cancel flow on a running job
    j2 = client.post("/api/v1/comfyui/jobs", json={"template_id": tid, "shot_id": shot["id"], "confirm_local_gpu": True, "comfyui_base_url": base_url}).json()
    assert j2["status"] == "running"
    cj = client.post(f"/api/v1/comfyui/jobs/{j2['id']}/cancel").json()
    assert cj["status"] == "cancelled" and record["interrupted"] >= 1

    # Original user project shots unaffected (verify new test project only)
    assert client.get(f"/api/v1/projects/{pid}/shots").json()[0]["action"] == "女主站在雨后的霓虹街头抬头望天"
