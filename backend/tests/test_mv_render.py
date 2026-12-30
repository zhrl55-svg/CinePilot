"""Tests for MV storyboard imagery planning, timeline fix and local ffmpeg MV assembly."""
from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

import pytest

from app.services.mv_storyboard import build_mv_storyboard


def test_mv_storyboard_ignores_analysis_headings_and_generates_english_prompts():
    prompt = (
        "《呼伦贝尔大草原》的歌词意境，可以概括为：\n"
        "一、歌词的四层意境\n"
        "1. 辽阔与自由\n"
        "- 蓝天、白云、绿草、河流构成一幅无边无际的草原画卷。\n"
        "三、用电影画面表达\n"
        "清晨，金色的阳光缓缓越过草原尽头。\n"
        "无边的绿色草海随风起伏，远处的河流如银色丝带般蜿蜒。\n"
        "一匹马静静站在山坡上，鬃毛随风飘动。\n"
        "镜头缓缓升高，草原、河流、群山逐渐展现在眼前。\n"
        "一个孤独的身影站在辽阔天地之间，凝望远方。\n"
        "风吹过草地，仿佛故乡正在轻声呼唤。\n"
        "夕阳染红天际，天地归于宁静，而那份对草原的眷恋却久久不散。\n"
    )
    draft = build_mv_storyboard(prompt, 10)
    assert draft is not None
    shots = draft["shots"]
    assert len(shots) == 10
    # First shots must be concrete morning / grass sea imagery, NOT the heading "1. 辽阔与自由"
    assert "清晨" in shots[0]["action"] or "蓝天" in shots[0]["action"] or "白云" in shots[0]["action"]
    for s in shots:
        assert not s["action"].startswith(("一、", "1.", "2."))
        assert len(s["visual_prompt"]) > 60
        assert s["visual_prompt"] and all(ord(ch) < 128 or ch in " ·—、，。赞美辽阔苍茫悠远宁静温柔思念深情母亲故乡故土眷恋怀" for ch in s["visual_prompt"][:120])
        assert s["shot_size"] in ("wide", "medium", "close_up", "extreme_wide")


def test_storyboard_timeline_contiguous(client):
    pid = client.post("/api/v1/projects", json={"name": "时间线测试", "aspect_ratio": "16:9"}).json()["id"]
    script = "清晨，金色的阳光缓缓越过草原尽头。\n一匹马静静站在山坡上，鬃毛随风飘动。\n夕阳染红天际，天地归于宁静。"
    client.post(f"/api/v1/projects/{pid}/scripts", json={"input_type": "lyrics", "content": script})
    job = client.post(f"/api/v1/projects/{pid}/storyboard-jobs", json={"target_shot_count": 5, "preserve_existing": False}).json()
    assert job["status"] == "succeeded"
    shots = client.get(f"/api/v1/projects/{pid}/shots").json()
    cursor = 0
    for s in shots:
        assert s["start_ms"] == cursor
        cursor += s["duration_ms"]
    # Append draft again and ensure no start_ms overlap
    client.post(f"/api/v1/projects/{pid}/storyboard-jobs", json={"target_shot_count": 3, "preserve_existing": True})
    jobs_data = client.get(f"/api/v1/projects/{pid}/jobs").json()
    jobs = jobs_data["items"] if isinstance(jobs_data, dict) else jobs_data
    jid = jobs[0]["job_id"] if "job_id" in jobs[0] else jobs[0]["id"]
    r = client.post(f"/api/v1/jobs/{jid}/apply?mode=append")
    assert r.status_code in (200, 201)
    shots2 = client.get(f"/api/v1/projects/{pid}/shots").json()
    cursor = 0
    for s in shots2:
        assert s["start_ms"] == cursor
        cursor += s["duration_ms"]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_mv_render_produces_playable_mp4(client, db_session_factory, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    api = "/api/v1"
    pid = client.post(f"{api}/projects", json={"name": "草原 MV 测试", "aspect_ratio": "16:9"}).json()["id"]
    s1 = client.post(f"{api}/projects/{pid}/shots", json={"order_index": 0, "start_ms": 0, "duration_ms": 1500, "action": "清晨，金色的阳光缓缓越过草原尽头。"}).json()
    s2 = client.post(f"{api}/projects/{pid}/shots", json={"order_index": 1, "start_ms": 1500, "duration_ms": 1500, "action": "夕阳染红天际，天地归于宁静。"}).json()

    # Create two tiny real mp4 files via ffmpeg lavfi
    from app.db.models import ComfyJob

    clips = []
    for idx, color in enumerate(("orange", "skyblue")):
        mp4 = tmp_path / f"clip_{idx}.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s=320x180:d=2:r=24", "-pix_fmt", "yuv420p", str(mp4)],
            check=True, timeout=30,
        )
        clips.append(str(mp4))

    # Insert succeeded ComfyJob rows directly bound to same session factory used by routes
    with db_session_factory() as db:
        db.add(ComfyJob(project_id=pid, shot_id=s1["id"], status="succeeded", submitted_workflow={}, result_files=[{"filename": "clip_0.mp4", "local_path": clips[0], "media_type": "video/mp4", "kind": "video"}]))
        db.add(ComfyJob(project_id=pid, shot_id=s2["id"], status="succeeded", submitted_workflow={}, result_files=[{"filename": "clip_1.mp4", "local_path": clips[1], "media_type": "video/mp4", "kind": "video"}]))
        db.commit()

    # Patch main.SessionLocal to test factory because background thread uses it
    import app.main as main_mod
    monkeypatch.setattr(main_mod, "SessionLocal", db_session_factory)

    plan = client.get(f"{api}/projects/{pid}/mv/plan").json()
    assert plan["ready_count"] == 2

    task = client.post(f"{api}/projects/{pid}/mv/render", json={"width": 320, "height": 180, "burn_subtitles": True, "use_score": True})
    assert task.status_code == 202, task.text
    tid = task.json()["task_id"]

    for _ in range(60):
        time.sleep(1)
        st = client.get(f"{api}/mv/renders/{tid}").json()
        if st["status"] in ("succeeded", "failed"):
            break
    assert st["status"] == "succeeded", st.get("error_message")
    out = Path(st["output_path"])
    assert out.is_file() and out.stat().st_size > 5000
    dl = client.get(st["download_url"])
    assert dl.status_code == 200 and dl.headers["content-type"].startswith("video/mp4")
