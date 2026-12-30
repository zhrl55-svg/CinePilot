"""Real end-to-end check: CinePilot service layer -> real local tela serve (auto-started) -> mp4."""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ["TELA_AUTO_START"] = "true"
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.db import models  # noqa: E402,F401
from app.db.base import Base  # noqa: E402
from app.services import tela as ts  # noqa: E402
from app.settings import settings  # noqa: E402

out = Path("D:/CinePilot/backend/data/e2e_tela_check")
out.mkdir(parents=True, exist_ok=True)
db_file = out / "e2e.db"
if db_file.exists():
    db_file.unlink()
engine = create_engine("sqlite:///" + db_file.as_posix(), connect_args={"check_same_thread": False})


@event.listens_for(engine, "connect")
def _fk(conn, _rec):
    cur = conn.cursor(); cur.execute("PRAGMA foreign_keys=ON"); cur.close()


Base.metadata.create_all(engine)
Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
settings.tela_base_url = "http://127.0.0.1:8765"
settings.tela_output_dir = str(out / "outputs")
settings.tela_auto_start = True
settings.tela_api_key = ""

with Session() as db:
    ts.ensure_tela_model_seeds(db)
    proj = models.Project(name="tela E2E", aspect_ratio="9:16")
    db.add(proj); db.flush()
    shot = models.Shot(project_id=proj.id, order_index=0, start_ms=0, duration_ms=3000,
                       action="A young woman sits at a sunlit kitchen table lifting a white cup and taking a slow sip, flat overcast morning light, 35mm documentary lens.",
                       shot_size="medium", camera_angle="eye_level", camera_motion="slow push in")
    db.add(shot); db.commit()
    shot_id = shot.id

    st = ts.get_status()
    print("status before:", st["online"], flush=True)
    started = ts.start_background()
    print("start:", {k: started.get(k) for k in ("started", "online", "managed", "pid", "message")}, flush=True)
    if not started.get("online"):
        sys.exit("tela serve failed to start")
    st = ts.get_status()
    print("status after start:", st["online"], st.get("source"), st.get("managed_pid"), st.get("models"), flush=True)
    pf = ts.preflight(db, shot, {})
    print("preflight:", pf["ok"], pf["summary"], "frames=", pf["computed_frames"], flush=True)
    if not pf["ok"]:
        sys.exit("preflight failed")
    job = ts.submit_job(db, shot, {})
    print("submitted job", job.id, "status", job.status, "remote", job.remote_video_id, flush=True)
    if job.status == "failed":
        print("submit error:", job.error_message); sys.exit(1)
    t0 = time.time()
    while time.time() - t0 < 300:
        time.sleep(5)
        job = ts.refresh_job_status(db, job)
        print(f"  {int(time.time()-t0):3d}s status={job.status} progress={job.progress}% err={job.error_message}", flush=True)
        if job.status in ("succeeded", "failed", "cancelled"):
            break
    print("FINAL:", ts.job_to_dict(job), flush=True)
    st2 = ts.get_status()
    print("status after:", st2["online"], st2.get("source"), st2.get("managed_pid"), flush=True)
    stop = ts.stop_background()
    print("stop:", stop, flush=True)
    sys.exit(0 if job.status == "succeeded" else 1)
