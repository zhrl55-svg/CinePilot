"""SQLite online backup & verified restore helpers (T505).

Uses SQLite's online backup API (`sqlite3.Connection.backup`) rather than copying a live
file mid-write. Restore writes to a fresh target path (never silently overwrites a non-empty
target without explicit confirmation flag).
"""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path


def create_backup(db_path: str | Path, backup_dir: str | Path) -> Path:
    db_path = Path(db_path)
    if not db_path.exists():
        raise FileNotFoundError(f"数据库文件不存在：{db_path}")
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    target = backup_dir / f"cinepilot-{stamp}.db"
    counter = 1
    while target.exists():
        target = backup_dir / f"cinepilot-{stamp}-{counter}.db"
        counter += 1

    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return target


def verify_backup(backup_path: str | Path) -> dict:
    backup_path = Path(backup_path)
    conn = sqlite3.connect(f"file:{backup_path}?mode=ro", uri=True)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        counts = {}
        for t in ("projects", "shots", "script_revisions", "characters", "scenes"):
            counts[t] = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] if t in tables else 0
        version = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0] if "alembic_version" in tables else None
    finally:
        conn.close()
    return {"ok": integrity == "ok" and not fk_violations, "integrity": integrity, "foreign_key_violations": len(fk_violations), "counts": counts, "alembic_version": version}


def restore_backup(backup_path: str | Path, target_db_path: str | Path, *, overwrite: bool = False) -> dict:
    target_db_path = Path(target_db_path)
    if target_db_path.exists() and target_db_path.stat().st_size > 0 and not overwrite:
        raise FileExistsError(f"目标数据库已存在且非空：{target_db_path}；如需覆盖请显式设置 overwrite=True")

    check = verify_backup(backup_path)
    if not check["ok"]:
        raise RuntimeError(f"备份文件完整性校验失败：{check}")

    src = sqlite3.connect(f"file:{Path(backup_path)}?mode=ro", uri=True)
    dst = sqlite3.connect(str(target_db_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return verify_backup(target_db_path)
