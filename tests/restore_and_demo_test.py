"""
Checks for restoring a snapshot of an older version, and for keeping demo mode
apart from the real settings and backups.
Run directly: python tests/restore_and_demo_test.py

Uses temporary directories — never touches ngs_tracker.db or ~/.ngs-tracker.
"""

import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest import mock

REPO = Path(__file__).parent.parent

failed = []


def check(label: str, condition: bool, detail="") -> None:
    ok = bool(condition)
    print(
        f"  {'OK  ' if ok else 'FAIL'}  {label}"
        + (f"  ({detail})" if detail != "" and not ok else "")
    )
    if not ok:
        failed.append(label)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ngs-tracker-restore-test-"))
    home, demo = tmp / "home", tmp / "demo"
    os.environ["HOME"] = os.environ["USERPROFILE"] = str(home)
    real = home / ".ngs-tracker" / "settings.json"
    real.parent.mkdir(parents=True)
    real_settings = json.dumps(
        {"rclone_remote": "cloud:real-backup", "users": ["user"]}
    )
    real.write_text(real_settings)
    for name in ("NGS_DB_PATH", "NGS_STORAGE_PATH", "NGS_SNAPSHOT_DIR"):
        os.environ.pop(name, None)
    os.environ["NGS_SETTINGS_DIR"] = str(demo)
    demo.mkdir()
    db_file, storage = tmp / "live.db", tmp / "store"
    storage.mkdir()
    (demo / "settings.json").write_text(
        json.dumps(
            {
                "db_path": str(db_file),
                "storage_path": str(storage),
                "snapshot_backup_dir": str(tmp / "backup"),
                "rclone_remote": "cloud:real-backup",
            }
        )
    )

    sys.path.insert(0, str(REPO))
    import backup
    from app import app
    from config import get_rclone_remote
    from models import Project, ResearchGroup, Researcher, WorkflowRun, db

    client = app.test_client()
    with app.app_context():
        researcher = Researcher(name="R", group=ResearchGroup(name="G"))
        run = WorkflowRun(
            project=Project(name="P", researcher=researcher), workflow_name="wf"
        )
        db.session.add(run)
        db.session.commit()

    print("\nRestoring a snapshot of an older version...\n")
    with mock.patch.object(backup, "_rclone_sync") as sync:
        with app.app_context():
            db.engine.dispose()
        conn = sqlite3.connect(db_file)
        with conn:
            conn.execute("ALTER TABLE workflow_run DROP COLUMN genome_release")
            conn.execute("ALTER TABLE project_script DROP COLUMN version_number")
        conn.close()
        old, _ = backup.run_snapshot()
        check("snapshot is synced to the remote", sync.call_count == 1)
        ts = Path(old).name[len("ngs_tracker_") : -len(".db.gz")]

        from migrations import upgrade_database

        with app.app_context():
            upgrade_database()
        page = client.post(
            "/setup",
            data={"action": "restore_snapshot", "snapshot_ts": ts},
            follow_redirects=True,
        ).get_data(as_text=True)
        check("restore is reported as successful", f"Restored to snapshot {ts}" in page)
        for url in ("/", "/runs", "/runs/1", "/projects/1"):
            check(f"{url} works without a restart", client.get(url).status_code == 200)

        print("\nDemo mode...\n")
        sync.reset_mock()
        os.environ["NGS_SNAPSHOT_DIR"] = str(tmp / "demo-snapshots")
        backup.run_snapshot()
        check(
            "demo snapshots are written",
            list((tmp / "demo-snapshots" / "db").glob("*.db.gz")),
        )
        check("but never synced", not get_rclone_remote() and sync.call_count == 0)

    client.get("/runs/1")
    client.post("/groups/new", data={"name": "G2"})
    check("real settings are unchanged", real.read_text() == real_settings)
    check(
        "nothing is added next to them",
        [p.name for p in real.parent.iterdir()] == ["settings.json"],
    )
    check("the change log goes to the demo directory", (demo / "changes.log").exists())

    print()
    if failed:
        print(f"FAILED: {len(failed)} check(s):")
        for label in failed:
            print(f"  {label}")
        return 1
    print("All restore and demo checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
