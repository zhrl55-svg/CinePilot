import io
import json
import zipfile
from datetime import datetime, timedelta, timezone

from app.db.models import ComfyJob, TelaJob


def test_adopted_video_is_used_for_preview_render_and_handoff(client, db_session_factory, tmp_path):
    api = "/api/v1"
    pid = client.post(f"{api}/projects", json={"name": "版本测试"}).json()["id"]
    shot = client.post(f"{api}/projects/{pid}/shots", json={"order_index": 0, "start_ms": 0, "duration_ms": 1500, "action": "测试"}).json()
    other = client.post(f"{api}/projects/{pid}/shots", json={"order_index": 1, "start_ms": 1500, "duration_ms": 1500, "action": "另一镜头"}).json()
    sid = shot["id"]
    now = datetime.now(timezone.utc)

    def file_info(name):
        path = tmp_path / name
        path.write_bytes(name.encode())
        return {"filename": name, "local_path": str(path), "media_type": "video/mp4", "kind": "video"}

    with db_session_factory() as db:
        old = TelaJob(project_id=pid, shot_id=sid, status="succeeded", created_at=now - timedelta(minutes=2), result_files=[file_info("old.mp4")])
        new = ComfyJob(project_id=pid, shot_id=sid, status="succeeded", created_at=now - timedelta(minutes=1), submitted_workflow={}, result_files=[file_info("new.mp4")])
        db.add_all([old, new])
        db.commit()
        old_id, new_id = old.id, new.id

    def media():
        return client.get(f"{api}/projects/{pid}/shot-media").json()["items"][0]

    assert media()["video"]["job_id"] == new_id
    assert len(media()["video_versions"]) == 2
    selection = {"source": "tela", "job_id": old_id, "filename": "old.mp4"}
    endpoint = f"{api}/shots/{sid}/video-selection"
    assert client.put(f"{api}/shots/{other['id']}/video-selection", json=selection).status_code == 404
    assert client.put(endpoint, json={**selection, "filename": "missing.mp4"}).status_code == 404
    response = client.put(endpoint, json=selection)
    assert response.status_code == 200, response.text
    assert response.json()["has_adopted_video"] is True
    assert media()["video"]["job_id"] == old_id
    assert media()["version"] == shot["version"]
    plan = client.get(f"{api}/projects/{pid}/mv/plan").json()
    assert plan["items"][0]["video"]["job_id"] == old_id
    handoff = client.get(f"{api}/projects/{pid}/mv/handoff")
    with zipfile.ZipFile(io.BytesIO(handoff.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["shots"][0]["video_job_id"] == old_id
        assert archive.read(manifest["shots"][0]["media"]) == b"old.mp4"

    assert client.delete(endpoint).json()["video"]["job_id"] == new_id
    assert media()["has_adopted_video"] is False


def test_missing_selected_file_falls_back_to_available_video(client, db_session_factory, tmp_path):
    pid = client.post("/api/v1/projects", json={"name": "缺失测试"}).json()["id"]
    sid = client.post(f"/api/v1/projects/{pid}/shots", json={"order_index": 0, "start_ms": 0, "duration_ms": 1500, "action": "测试"}).json()["id"]
    path = tmp_path / "available.mp4"
    path.write_bytes(b"video")
    with db_session_factory() as db:
        job = ComfyJob(project_id=pid, shot_id=sid, status="succeeded", submitted_workflow={}, result_files=[
            {"filename": "available.mp4", "local_path": str(path), "kind": "video"},
            {"filename": "image.png", "local_path": str(path), "kind": "image"},
        ])
        db.add(job)
        db.commit()
        jid = job.id
    endpoint = f"/api/v1/shots/{sid}/video-selection"
    assert client.put(endpoint, json={"source": "comfyui", "job_id": jid, "filename": "available.mp4"}).status_code == 200
    path.unlink()
    item = client.get(f"/api/v1/projects/{pid}/shot-media").json()["items"][0]
    assert item["video"] is None
    assert item["video_versions"] == []
