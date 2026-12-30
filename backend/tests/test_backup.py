"""T505: backup/restore drill on temporary DB copies (never touches live user data)."""
import sqlite3

import pytest

from app.db import models  # noqa: F401
from app.db.base import Base, make_engine
from app.services.backup import create_backup, restore_backup, verify_backup


def test_backup_verify_and_restore_drill(tmp_path):
    src_db = tmp_path / "source.db"
    eng = make_engine("sqlite:///" + str(src_db))
    Base.metadata.create_all(eng)
    eng.dispose()

    conn = sqlite3.connect(str(src_db))
    conn.execute("INSERT INTO projects (id,name,project_type,aspect_ratio,target_duration_ms,language,status,revision,created_at,updated_at) VALUES ('p-bak','备份演练MV','music_video','16:9',20000,'zh-CN','draft',1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)")
    conn.execute("INSERT INTO shots (id,project_id,order_index,start_ms,duration_ms,shot_size,camera_angle,camera_motion,action,narrative_purpose,director_notes,version,created_at,updated_at) VALUES ('s-bak','p-bak',0,0,5000,'wide','eye_level','static','备份测试镜头','','',1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)")
    conn.commit()
    conn.close()

    bak = create_backup(src_db, tmp_path / "backups")
    report = verify_backup(bak)
    assert report["ok"] is True and report["counts"]["projects"] == 1 and report["counts"]["shots"] == 1

    # Refuse accidental overwrite of non-empty target without explicit flag
    with pytest.raises(FileExistsError):
        restore_backup(bak, src_db, overwrite=False)

    restored_db = tmp_path / "restored.db"
    rep2 = restore_backup(bak, restored_db)
    assert rep2["ok"] is True
    c2 = sqlite3.connect(str(restored_db))
    assert c2.execute("SELECT action FROM shots WHERE id='s-bak'").fetchone()[0] == "备份测试镜头"
    c2.close()
