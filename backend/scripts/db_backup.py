"""CLI for SQLite backup / verify / restore.

Usage (inside backend/, venv active):
  python scripts/db_backup.py backup [--db cinepilot.db] [--dir backups]
  python scripts/db_backup.py verify --file backups/cinepilot-....db
  python scripts/db_backup.py restore --file backups/....db --target restored.db [--overwrite]

Restore to a fresh target file by default; overwriting a live database requires stopping uvicorn
and passing --overwrite explicitly (the existing target is backed up first into backups/).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.backup import create_backup, restore_backup, verify_backup  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="CinePilot SQLite backup/restore tool")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_b = sub.add_parser("backup")
    p_b.add_argument("--db", default="cinepilot.db")
    p_b.add_argument("--dir", default="backups")

    p_v = sub.add_parser("verify")
    p_v.add_argument("--file", required=True)

    p_r = sub.add_parser("restore")
    p_r.add_argument("--file", required=True)
    p_r.add_argument("--target", required=True)
    p_r.add_argument("--overwrite", action="store_true")

    args = parser.parse_args()
    if args.cmd == "backup":
        out = create_backup(args.db, args.dir)
        print(f"backup_created: {out}")
        print(verify_backup(out))
    elif args.cmd == "verify":
        print(verify_backup(args.file))
    elif args.cmd == "restore":
        target = Path(args.target)
        if args.overwrite and target.exists() and target.stat().st_size > 0:
            safety = create_backup(target, target.parent / "backups")
            print(f"safety_backup_before_overwrite: {safety}")
        print(restore_backup(args.file, args.target, overwrite=args.overwrite))


if __name__ == "__main__":
    main()
