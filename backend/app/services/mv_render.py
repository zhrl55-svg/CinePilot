"""Local MV assembly service (ffmpeg video concat + crossfade + subtitles + procedural ambient score).

All processing happens locally with ffmpeg + Python stdlib (zero cloud calls, zero licensing cost).
"""
from __future__ import annotations

import array
import json
import math
import subprocess
import threading
import time
import wave
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.db.models import ComfyJob, Shot, TelaJob
from app.services.storyboard import list_project_shots

# In-memory MV render tasks: task_id -> {status, progress, stage, output_path, ...}
_TASKS: dict[str, dict] = {}
_LOCK = threading.Lock()


def _render_root() -> Path:
    root = Path("data/mv_renders")
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def _srt_time(ms: float) -> str:
    ms_i = max(0, int(round(ms)))
    h, rem = divmod(ms_i, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms_r = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms_r:03d}"


def _escape_font(path: str) -> str:
    # ffmpeg filter syntax needs forward slashes and escaped drive colon
    p = path.replace("\\", "/")
    return p.replace(":", "\\:")


def compute_shot_fingerprint(db: Session, shot_id: str) -> str:
    """Stable signature of what a shot's video was generated from:
    prompt text, camera/visual fields, and reference image IDs + roles."""
    import hashlib

    from app.db.models import Shot
    from app.services.shot_refs import list_shot_refs

    shot = db.get(Shot, shot_id)
    ref_sig = [(r.id, r.role, r.size_bytes) for r in list_shot_refs(db, shot_id)]
    basis = {
        "visual_en": (shot.director_notes or "").strip() if shot else "",
        "action": (shot.action or "").strip() if shot else "",
        "size": shot.shot_size if shot else "",
        "angle": shot.camera_angle if shot else "",
        "motion": shot.camera_motion if shot else "",
        "duration_ms": shot.duration_ms if shot else 0,
        "refs": ref_sig,
    }
    return hashlib.sha256(json.dumps(basis, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:32]


def _playback_url(source: str, job_id: str, filename: str) -> str:
    prefix = "/api/v1/tela/jobs" if source == "tela" else "/api/v1/comfyui/jobs"
    from urllib.parse import quote
    return f"{prefix}/{job_id}/files/{quote(filename or '')}"


def list_shot_videos(db: Session, shot_id: str) -> list[dict]:
    """All available local video versions for a shot, newest first."""
    candidates: list[tuple[float, dict]] = []
    current_fp = compute_shot_fingerprint(db, shot_id)
    for model_cls in (TelaJob, ComfyJob):
        rows = db.scalars(
            select(model_cls).where(model_cls.shot_id == shot_id, model_cls.status == "succeeded")
        ).all()
        for r in rows:
            created_ts = r.created_at.timestamp() if r.created_at else 0.0
            for f in (r.result_files or []):
                if f.get("kind") and f.get("kind") != "video":
                    continue
                if f.get("media_type") and not str(f["media_type"]).startswith("video/"):
                    continue
                lp = f.get("local_path")
                if lp and Path(lp).is_file():
                    src = "tela" if model_cls is TelaJob else "comfyui"
                    fname = str(f.get("filename") or "")
                    cand = {
                        "path": str(Path(lp).resolve()),
                        "filename": fname,
                        "source": src,
                        "job_id": r.id,
                        "created_at": created_ts,
                        "download_url": f.get("download_url") or _playback_url(src, r.id, fname),
                        "stale": bool(getattr(r, "shot_fingerprint", None)) and getattr(r, "shot_fingerprint", None) != current_fp,
                        "fingerprint_known": bool(getattr(r, "shot_fingerprint", None)),
                    }
                    candidates.append((created_ts, cand))
    candidates.sort(key=lambda row: row[0], reverse=True)
    return [item for _, item in candidates]


def adopted_video(shot: Shot, videos: list[dict]) -> dict | None:
    """Resolve the adopted video, falling back to the newest available file."""
    return next((v for v in videos if v["source"] == shot.selected_video_source
                 and v["job_id"] == shot.selected_video_job_id
                 and v["filename"] == shot.selected_video_filename), videos[0] if videos else None)


def find_shot_video(db: Session, shot_id: str) -> dict | None:
    shot = db.get(Shot, shot_id)
    return adopted_video(shot, list_shot_videos(db, shot_id)) if shot else None


def build_mv_plan(db: Session, project_id: str) -> dict:
    shots = list_project_shots(db, project_id)
    items = []
    missing = []
    stale_count = 0
    cursor = 0
    for idx, s in enumerate(shots):
        versions = list_shot_videos(db, s.id)
        v = adopted_video(s, versions)
        dur_ms = s.duration_ms
        is_stale = bool(v and v.get("stale"))
        if is_stale:
            stale_count += 1
        items.append({
            "index": idx,
            "shot_id": s.id,
            "caption": (s.action or "").strip(),
            "duration_ms": dur_ms,
            "start_ms": cursor,
            "video": v,
            "video_versions": versions,
            "stale": is_stale,
        })
        if not v:
            missing.append(f"S{idx + 1:03d}")
        cursor += dur_ms
    return {
        "project_id": project_id,
        "shot_count": len(shots),
        "stale_count": stale_count,
        "ready_count": len(shots) - len(missing),
        "missing_shot_labels": missing,
        "total_duration_ms": cursor,
        "items": items,
    }


def shot_media_summary(db: Session, project_id: str) -> dict:
    shots = list_project_shots(db, project_id)
    items = []
    for idx, s in enumerate(shots):
        items.append(shot_media_item(db, s, idx))
    ready = sum(1 for i in items if i["status"] == "ready")
    stale = sum(1 for i in items if i["status"] == "stale")
    return {"project_id": project_id, "shot_count": len(shots), "ready_count": ready, "stale_count": stale, "items": items}


def shot_media_item(db: Session, shot: Shot, index: int | None = None) -> dict:
    versions = list_shot_videos(db, shot.id)
    video = adopted_video(shot, versions)
    explicit = bool(video and video["source"] == shot.selected_video_source
                    and video["job_id"] == shot.selected_video_job_id
                    and video["filename"] == shot.selected_video_filename)
    return {
        "index": shot.order_index if index is None else index, "shot_id": shot.id, "caption": (shot.action or "").strip(),
        "duration_ms": shot.duration_ms, "start_ms": shot.start_ms, "version": shot.version,
        "video": video, "video_versions": versions, "has_adopted_video": explicit,
        "status": "missing" if not video else "stale" if video["stale"] else "ready",
    }


def generate_ambient_score(wav_path: Path, duration_s: float, sr: int = 22050) -> None:
    """Synthesize a slow pentatonic grassland ambient score (strings/horsehead-fiddle-like drone + gentle bell harmonics).

    Pure stdlib synthesis with echo/reverb comb filter for spaciousness.
    """
    n_samples = int(duration_s * sr)
    # D pentatonic frequencies (D3, F3, G3, A3, C4, D4, E4, G4, A4)
    pentatonic = [146.83, 174.61, 196.00, 220.00, 261.63, 293.66, 329.63, 392.00, 440.00]
    # Slow melodic contour phrases (note_index, beat_index) — meditative, slow tempo
    melody_notes = [
        (4, 0.0, 3.5), (3, 3.2, 3.0), (2, 6.0, 4.0), (1, 10.0, 4.5), (2, 14.5, 4.0),
        (4, 18.5, 3.5), (5, 22.0, 4.0), (6, 26.0, 4.5), (5, 30.5, 4.0), (3, 34.5, 5.0),
        (4, 39.5, 4.0), (2, 43.5, 4.5), (1, 48.0, 5.0), (0, 53.0, 7.0),
    ]
    bpm = 48.0
    beat_s = 60.0 / bpm  # 1.25s per beat

    buf = array.array("f", [0.0]) * n_samples
    # 1. Warm low drone (D2 + A2 with slow breathing modulation)
    for i in range(n_samples):
        t = i / sr
        breath = 0.85 + 0.15 * math.sin(2 * math.pi * t / 11.0)
        fade = min(1.0, t / 3.0) * min(1.0, (duration_s - t) / 4.0)
        drone = (math.sin(2 * math.pi * 73.42 * t) * 0.055 + math.sin(2 * math.pi * 110.0 * t) * 0.03 + math.sin(2 * math.pi * 146.83 * t) * 0.02) * breath * fade
        buf[i] = drone

    # 2. Sustained fiddle-like melody voices (detuned harmonics + slow vibrato)
    for note_idx, start_b, dur_b in melody_notes:
        f0 = pentatonic[note_idx]
        t0 = start_b * beat_s * 0.75
        dsec = dur_b * beat_s * 0.95
        s0 = int(t0 * sr)
        s1 = min(n_samples, int((t0 + dsec) * sr))
        for i in range(s0, s1):
            t_local = (i - s0) / sr
            env = math.sin(math.pi * min(1.0, t_local / max(dsec, 0.1))) ** 0.8
            vib = 1.0 + 0.003 * math.sin(2 * math.pi * 5.2 * t_local)
            ph = 2 * math.pi * f0 * t_local * vib
            tone = (math.sin(ph) * 0.06 + math.sin(2 * ph) * 0.022 + math.sin(3 * ph) * 0.01 + math.sin(4 * ph) * 0.005)
            buf[i] += tone * env

    # 3. Soft high bell shimmer every ~4 beats
    for k in range(int(duration_s / 5.0) + 1):
        t0 = k * 5.2 + 1.0
        if t0 >= duration_s - 2:
            break
        f0 = pentatonic[5 + (k % 3)] * 2.0
        s0 = int(t0 * sr)
        s1 = min(n_samples, s0 + int(4.5 * sr))
        for i in range(s0, s1):
            t_local = (i - s0) / sr
            env = math.exp(-t_local * 1.1)
            tone = math.sin(2 * math.pi * f0 * t_local) + 0.35 * math.sin(2 * math.pi * f0 * 2.01 * t_local)
            buf[i] += tone * env * 0.012

    # 4. Simple multi-tap stereo-like delay/reverb into mono master
    out = array.array("h", [0]) * n_samples
    delays = [(int(0.31 * sr), 0.28), (int(0.57 * sr), 0.22), (int(0.89 * sr), 0.16), (int(1.23 * sr), 0.1)]
    for i in range(n_samples):
        acc = buf[i]
        for d, gain in delays:
            if i >= d:
                acc += buf[i - d] * gain
        # Soft clip and 16-bit normalize
        acc = math.tanh(acc * 1.4) * 0.78
        out[i] = max(-32768, min(32767, int(acc * 32767)))

    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(out.tobytes())


def _write_srt(srt_path: Path, plan_items: list[dict], end_ms: int) -> None:
    lines = []
    for idx, it in enumerate(plan_items, 1):
        start = it["start_ms"] + 250
        end = min(end_ms, it["start_ms"] + it["duration_ms"] - 200)
        cap = (it.get("caption") or "").replace("\n", " ").strip()
        if len(cap) > 32:
            # Wrap nicely into two lines
            mid = len(cap) // 2
            cap = cap[:mid] + "\n" + cap[mid:]
        lines.append(f"{idx}\n{_srt_time(start)} --> {_srt_time(end)}\n{cap}\n")
    srt_path.write_text("\n".join(lines), encoding="utf-8")


def _execute_mv_render(task_id: str, session_factory, project_id: str, width: int, height: int, burn_subtitles: bool, use_score: bool, timeline: list[dict] | None = None) -> None:
    def _update(**kw):
        with _LOCK:
            _TASKS[task_id].update(kw)

    _update(status="running", progress=2, stage="准备镜头素材")
    try:
        with session_factory() as db:
            plan = build_mv_plan(db, project_id)
        if timeline:
            by_id = {it["shot_id"]: it for it in plan["items"]}
            edited = []
            for row in timeline:
                item = by_id.get(row["shot_id"])
                if item:
                    item = dict(item)
                    selected_job_id = row.get("video_job_id")
                    if selected_job_id:
                        selected_filename = row.get("video_filename")
                        selected_video = next((v for v in item.get("video_versions", []) if v.get("job_id") == selected_job_id and (not selected_filename or v.get("filename") == selected_filename)), None)
                        item["video"] = selected_video or item.get("video")
                    item["duration_ms"] = max(500, min(600000, int(row["duration_ms"])))
                    item["trim_start_ms"] = max(0, int(row.get("trim_start_ms", 0)))
                    item["transition_ms"] = max(0, min(1500, int(row.get("transition_ms", 350))))
                    edited.append(item)
            plan["items"] = edited
        ready_items = [it for it in plan["items"] if it["video"]]
        if not ready_items:
            raise RuntimeError("项目中还没有任何镜头生成结果（succeeded），请先生成镜头视频后再合成 MV。")

        work_dir = _render_root() / project_id
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dir = work_dir
        # Recompute cumulative timeline for ready items only (missing shots skipped cleanly)
        cursor = 0
        for it in ready_items:
            it["start_ms"] = cursor
            cursor += it["duration_ms"]

        # Step A: normalize each clip to target resolution, fps 24, exact duration via setpts/loop
        norm_paths: list[str] = []
        norm_durs: list[float] = []
        for idx, it in enumerate(ready_items):
            src = it["video"]["path"]
            target_s = it["duration_ms"] / 1000.0
            trim_s = it.get("trim_start_ms", 0) / 1000.0
            dst = work_dir / f"_clip_{idx:03d}.mp4"
            # Probe source duration
            pr = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src],
                capture_output=True, text=True, timeout=30,
            )
            try:
                src_s = float(pr.stdout.strip())
            except ValueError:
                src_s = target_s
            src_s = max(0.2, src_s)
            # Speed factor: adjust playback speed to match target duration (clamped 0.25x..4x for natural motion)
            ratio = max(0.25, min(4.0, src_s / target_s))
            pts_factor = 1.0 / ratio
            vf = (
                f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},fps=24,setsar=1,setpts={pts_factor:.5f}*PTS"
            )
            cmd = [
                "ffmpeg", "-y", "-v", "error", "-ss", f"{trim_s:.3f}", "-stream_loop", "-1", "-i", src,
                "-t", f"{target_s:.3f}", "-vf", vf, "-an",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", str(dst),
            ]
            subprocess.run(cmd, check=True, timeout=180, capture_output=True)
            norm_paths.append(str(dst))
            norm_durs.append(target_s)
            _update(progress=10 + int(40 * (idx + 1) / len(ready_items)), stage=f"标准化镜头 {idx + 1}/{len(ready_items)}")

        # Step B: crossfade concat using xfade filter chain
        _update(progress=55, stage="拼接镜头与叠化转场")
        fade_d = 0.35
        inputs = []
        for p in norm_paths:
            inputs.extend(["-i", p])
        filter_parts: list[str] = []
        prev_label = "0:v"
        acc_dur = norm_durs[0]
        for i in range(1, len(norm_paths)):
            fade_d = max(0.0, min(1.5, ready_items[i].get("transition_ms", 350) / 1000.0))
            offset = max(0.05, acc_dur - fade_d)
            out_label = f"v{i}"
            filter_parts.append(f"[{prev_label}][{i}:v]xfade=transition=fade:duration={fade_d}:offset={offset:.3f}[{out_label}]")
            prev_label = out_label
            acc_dur = offset + norm_durs[i]
        total_dur = acc_dur

        vcat_path = work_dir / "_vcat.mp4"
        # Add fade in and fade out on video
        fade_out_start = max(0.0, total_dur - 1.0)
        vfc = ";".join(filter_parts)
        vfc += f";[{prev_label}]fade=t=in:st=0:d=0.8,fade=t=out:st={fade_out_start:.3f}:d=1.0[vout]"

        concat_cmd = [
            "ffmpeg", "-y", "-v", "error", *inputs,
            "-filter_complex", vfc, "-map", "[vout]", "-r", "24",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            str(vcat_path),
        ]
        subprocess.run(concat_cmd, check=True, timeout=300, capture_output=True)

        # Step C: subtitles + ambient score
        _update(progress=80, stage="合成配乐与意境字幕")
        ts_label = time.strftime("%Y%m%d-%H%M%S")
        final_path = out_dir / f"MV_{ts_label}.mp4"
        cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(vcat_path)]
        score_path = work_dir / "ambient_score.wav"
        if use_score:
            generate_ambient_score(score_path, total_dur + 2.0)
            cmd += ["-i", str(score_path)]

        v_out_label = "0:v"
        filters: list[str] = []
        if burn_subtitles:
            srt_path = out_dir / "subtitles.srt"
            _write_srt(srt_path, ready_items, int(total_dur * 1000))
            # Choose an available CJK font
            font_candidates = [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf"]
            font = next((f for f in font_candidates if Path(f).is_file()), "")
            font_arg = "FontName=Microsoft YaHei," if font else ""
            style = f"{font_arg}FontSize=18,PrimaryColour=&H00FFFFFF,OutlineColour=&H80000000,BorderStyle=1,Outline=1.5,Shadow=0,Alignment=2,MarginV=38"
            srt_escaped = _escape_font(str(srt_path))
            filters.append(f"[0:v]subtitles='{srt_escaped}':force_style='{style}'[vsub]")
            v_out_label = "vsub"

        if filters:
            cmd += ["-filter_complex", ";".join(filters), "-map", f"[{v_out_label}]"]
        else:
            cmd += ["-map", "0:v"]
        if use_score:
            cmd += ["-map", "1:a", "-c:a", "aac", "-b:a", "160k", "-af", "afade=t=out:st=" + f"{max(0.0, total_dur - 3.0):.2f}" + ":d=3.0"]
        cmd += ["-t", f"{total_dur:.3f}", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-shortest", str(final_path)]
        subprocess.run(cmd, check=True, timeout=300, capture_output=True)

        # Cleanup temporary normalized clips to save disk
        for p in norm_paths:
            try:
                Path(p).unlink(missing_ok=True)
            except OSError:
                pass
        try:
            vcat_path.unlink(missing_ok=True)
        except OSError:
            pass

        _update(
            status="succeeded", progress=100, stage="完成",
            output_path=str(final_path),
            download_url=f"/api/v1/mv/renders/{task_id}/files/{final_path.name}",
            file_size_mb=round(final_path.stat().st_size / 1024 / 1024, 2),
            duration_seconds=round(total_dur, 2),
        )
    except subprocess.CalledProcessError as exc:
        err_txt = (exc.stderr or b"").decode("utf-8", errors="replace")[:600] if isinstance(exc.stderr, bytes) else str(exc.stderr)[:600]
        _update(status="failed", stage="合成失败", error_message=f"ffmpeg 执行失败：{err_txt}")
    except Exception as exc:
        _update(status="failed", stage="合成失败", error_message=str(exc)[:600])


def start_mv_render(db: Session, project_id: str, session_factory, *, width: int = 1280, height: int = 720, burn_subtitles: bool = True, use_score: bool = True, timeline: list[dict] | None = None) -> dict:
    plan = build_mv_plan(db, project_id)
    if plan["ready_count"] == 0:
        raise ApiError(409, "MV_NO_SHOTS_READY", "当前项目还没有已生成成功的镜头视频（tela 或 ComfyUI），请先在「本地 tela H3」或「本地 ComfyUI」页面为镜头生成视频。")
    task_id = f"mv_{int(time.time())}_{project_id[:6]}"
    with _LOCK:
        _TASKS[task_id] = {
            "task_id": task_id, "project_id": project_id, "status": "queued", "progress": 0,
            "stage": "排队中", "ready_shots": plan["ready_count"], "total_shots": plan["shot_count"],
            "skipped_shots": plan["missing_shot_labels"],
        }
    th = threading.Thread(target=_execute_mv_render, args=(task_id, session_factory, project_id, width, height, burn_subtitles, use_score, timeline), daemon=True)
    th.start()
    return dict(_TASKS[task_id])


def get_mv_task(task_id: str) -> dict | None:
    with _LOCK:
        t = _TASKS.get(task_id)
        return dict(t) if t else None


def list_project_mv_tasks(project_id: str) -> list[dict]:
    with _LOCK:
        return [dict(t) for t in _TASKS.values() if t.get("project_id") == project_id]
