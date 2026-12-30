"""
Tests for snapshot skipping and pruning (backup.py).
Run directly: python tests/snapshot_test.py

Uses temporary directories and stubbed settings — never touches
ngs_tracker.db or ~/.ngs-tracker/settings.json.
"""

import gzip
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

REPO = Path(__file__).parent.parent
sys.path.insert(0, str(REPO))

import backup  # noqa: E402

failed = []


def check(label: str, condition: bool) -> None:
    print(f"  {'OK  ' if condition else 'FAIL'}  {label}")
    if not condition:
        failed.append(label)


class FakeClock(datetime):
    """Advances one minute per call, so each snapshot gets its own timestamp."""

    current = datetime(2026, 1, 1)

    @classmethod
    def now(cls):
        cls.current += timedelta(minutes=1)
        return cls.current


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ngs-tracker-snapshot-test-"))
    live, storage, dest = tmp / "live.db", tmp / "uploads", tmp / "backup"
    storage.mkdir()
    (storage / "a.txt").write_text("a")

    def execute(sql: str) -> None:
        conn = sqlite3.connect(live)
        with conn:
            conn.execute(sql)
        conn.close()

    def rows() -> list:
        conn = sqlite3.connect(live)
        result = [r[0] for r in conn.execute("SELECT v FROM t ORDER BY v")]
        conn.close()
        return result

    def snaps() -> list:
        return sorted((dest / "db").glob("ngs_tracker_*.db.gz"))

    def ts_of(path) -> str:
        return Path(path).name[len("ngs_tracker_") : -len(".db.gz")]

    def uploads_copy(snapshot) -> Path:
        if backup._RSYNC_AVAILABLE:
            return dest / "uploads" / ts_of(snapshot)
        return dest / f"uploads_{ts_of(snapshot)}.tar.gz"

    execute("CREATE TABLE t (v INTEGER)")
    execute("INSERT INTO t VALUES (1)")

    last_time = mock.Mock()
    sync = mock.Mock()
    with mock.patch.multiple(
        backup,
        datetime=FakeClock,
        get_snapshot_backup_dir=lambda: str(dest),
        get_snapshot_keep=lambda: 3,
        get_rclone_remote=lambda: "remote:x",
        load_settings=lambda: {"db_path": str(live), "storage_path": str(storage)},
        set_last_snapshot_time=last_time,
        _rclone_sync=sync,
    ):
        print("\nSkipping unchanged databases...\n")
        first, _ = backup.run_snapshot()
        check("first snapshot is written", first and Path(first).exists())

        last_time.reset_mock()
        sync.reset_mock()
        path, err = backup.run_snapshot()
        check("unchanged database is skipped", path is None and err is None)
        check("no extra snapshot on disk", len(snaps()) == 1)
        check("last-checked time still updated", last_time.call_count == 1)
        check("rclone sync still runs", sync.call_count == 1)
        check(
            "no temporary files left behind",
            {p.name for p in (dest / "db").iterdir()}
            == {Path(first).name, Path(first).name + ".sha256"},
        )

        sync.side_effect = RuntimeError("offline")
        check("sync error returned on skip", backup.run_snapshot() == (None, "offline"))
        sync.side_effect = None

        execute("UPDATE t SET v = 2")
        check("changed row gives a new snapshot", backup.run_snapshot()[0])
        execute("CREATE TABLE u (w TEXT)")
        latest, _ = backup.run_snapshot()
        check("schema change gives a new snapshot", latest)

        print("\nUnreliable newest snapshot...\n")
        Path(latest).write_bytes(b"corrupt")
        latest, _ = backup.run_snapshot()
        check("corrupt newest snapshot is not trusted", latest)

        execute("INSERT INTO t VALUES (3)")
        uploads_fn = "_rsync_uploads" if backup._RSYNC_AVAILABLE else "tarfile.open"
        with mock.patch(f"backup.{uploads_fn}", side_effect=RuntimeError("disk")):
            backup.run_snapshot()
        check("failed uploads copy is retried", backup.run_snapshot()[0])
        check("then skipped once it succeeds", backup.run_snapshot()[0] is None)

        marked = snaps()[-2]
        listed = {s["ts"]: s for s in backup.list_snapshots()}
        check(
            "failed uploads copy is not listed as available",
            backup.uploads_copy_failed(marked)
            and not listed[ts_of(marked)]["has_uploads"],
        )
        (storage / "live.txt").write_text("live")
        check(
            "restoring it leaves live uploads alone",
            backup.restore_snapshot(ts_of(marked), mock.Mock()) is False
            and (storage / "live.txt").exists(),
        )

        if backup._RSYNC_AVAILABLE:
            shutil.rmtree(dest / "uploads" / ts_of(snaps()[-1]))
        else:
            uploads_copy(snaps()[-1]).unlink()
        check("missing uploads copy is replaced", backup.run_snapshot()[0])

        # Damage an index without changing any rows, with a matching checksum
        execute("CREATE INDEX idx ON t (v)")
        latest, _ = backup.run_snapshot()
        bad = tmp / "bad.db"
        bad.write_bytes(gzip.decompress(Path(latest).read_bytes()))
        conn = sqlite3.connect(bad)
        page = conn.execute(
            "SELECT rootpage FROM sqlite_master WHERE name = 'idx'"
        ).fetchone()[0]
        size = conn.execute("PRAGMA page_size").fetchone()[0]
        conn.close()
        data = bytearray(bad.read_bytes())
        data[(page - 1) * size + 3 : (page - 1) * size + 5] = b"\0\0"  # no cells
        bad.write_bytes(data)
        check(
            "damaged index leaves the content hash equal",
            backup._db_content_hash(bad) == backup._db_content_hash(live),
        )
        Path(latest).write_bytes(gzip.compress(bytes(data)))
        backup._sidecar(Path(latest)).write_text(backup._sha256(Path(latest)))
        check("snapshot failing integrity_check is replaced", backup.run_snapshot()[0])

        copy = uploads_copy(snaps()[-1])
        hidden = tmp / "hidden"
        copy.rename(hidden)
        check(
            "restore reports a missing uploads copy",
            backup.restore_snapshot(ts_of(snaps()[-1]), mock.Mock()) is False,
        )
        hidden.rename(copy)

        execute("INSERT INTO t VALUES (3)")
        with mock.patch(f"backup.{uploads_fn}", side_effect=KeyboardInterrupt):
            try:
                backup.run_snapshot()
            except KeyboardInterrupt:
                pass
        check(
            "interrupted uploads copy is not listed as available",
            not backup.list_snapshots()[0]["has_uploads"],
        )
        check("interrupted uploads copy is retried", backup.run_snapshot()[0])
        execute("DELETE FROM t WHERE rowid = (SELECT max(rowid) FROM t)")
        backup.run_snapshot()

        # Damaged ones are kept besides the limit; not part of what follows
        for path in snaps():
            if backup._is_damaged(path):
                path.unlink()

        print("\nPruning and restore...\n")
        check("pruned to the keep limit", len(snaps()) == 3)
        for v in (4, 5, 6):
            execute(f"INSERT INTO t VALUES ({v})")
            backup.run_snapshot()
        oldest = ts_of(snaps()[0])
        execute("INSERT INTO t VALUES (7)")
        safety, _ = backup.run_snapshot(protect_ts=oldest)
        check("restore target survives pruning", ts_of(snaps()[0]) == oldest)
        if backup._RSYNC_AVAILABLE:
            check("its uploads survive too", (dest / "uploads" / oldest).is_dir())
        backup.restore_snapshot(oldest, mock.Mock())
        check("oldest snapshot is restored", rows() == [2, 3, 4])
        backup.restore_snapshot(ts_of(safety), mock.Mock())
        check("safety snapshot undoes the restore", rows() == [2, 3, 4, 5, 6, 7])

        execute("INSERT INTO t VALUES (8)")
        backup.run_snapshot()
        check("next snapshot prunes back to the limit", len(snaps()) == 3)

        manual = storage / "manual.txt"
        manual.write_text("added outside the app")
        forced, _ = backup.run_snapshot(force=True)
        check("forced snapshot ignores the unchanged database", forced)
        backup.restore_snapshot(ts_of(snaps()[0]), mock.Mock())
        manual.unlink(missing_ok=True)
        backup.restore_snapshot(ts_of(forced), mock.Mock())
        check(
            "it keeps files added directly",
            manual.exists() and manual.read_text() == "added outside the app",
        )

        backup.run_snapshot()
        with mock.patch.object(backup, "get_snapshot_keep", lambda: 1):
            skipped = backup.run_snapshot()[0] is None
        check("skipped check applies a lower keep limit", skipped and len(snaps()) == 1)

        print("\nEdge cases...\n")
        execute("INSERT INTO u VALUES ('a' || char(0) || 'b')")
        backup.run_snapshot()
        execute("UPDATE u SET w = 'a' || char(0) || 'c'")
        check("edit after a NUL character is noticed", backup.run_snapshot()[0])
        execute("UPDATE u SET w = CAST(w AS BLOB)")
        check("change of value type is noticed", backup.run_snapshot()[0])

        # Same second, then a clock that moved back a day
        newest = datetime.strptime(ts_of(snaps()[-1]), "%Y%m%d_%H%M%S")
        kept = []
        with mock.patch.object(backup, "get_snapshot_keep", lambda: 1):
            for days in (0, 0, 0, 1):
                clock = mock.Mock(wraps=datetime)
                clock.now = lambda days=days: newest - timedelta(days=days)
                execute("INSERT INTO t VALUES (0)")
                with mock.patch.object(backup, "datetime", clock):
                    path, _ = backup.run_snapshot()
                kept.append(Path(path).exists())
        check("new snapshots are never pruned as the oldest", all(kept))
        execute("DELETE FROM t WHERE v = 0")

        print("\nOverlapping and unsafe restores...\n")
        execute("INSERT INTO t VALUES (9)")
        verify = backup._verify_and_store

        def slow_verify(path):
            time.sleep(0.3)
            return verify(path)

        results = []
        with mock.patch.object(backup, "_verify_and_store", slow_verify):
            threads = [
                threading.Thread(target=lambda: results.append(backup.run_snapshot()))
                for _ in range(2)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        check(
            "simultaneous snapshots don't duplicate",
            len(results) == 2 and sum(r[0] is None for r in results) == 1,
        )

        # The target is the newest snapshot, made within the same second
        target = snaps()[-1]
        before = target.read_bytes()
        (storage / "a.txt").write_text("changed")
        execute("INSERT INTO t VALUES (10)")
        same_second = mock.Mock(wraps=datetime)
        same_second.now = lambda: datetime.strptime(ts_of(target), "%Y%m%d_%H%M%S")
        with mock.patch.object(backup, "datetime", same_second):
            warnings = backup.restore_with_safety_copy(ts_of(target), mock.Mock())
        check(
            "safety copy never overwrites the target",
            target.read_bytes() == before and 10 not in rows(),
        )
        check(
            "the target's own uploads are restored",
            warnings == [] and (storage / "a.txt").read_text() == "a",
        )

        execute("INSERT INTO t VALUES (11)")
        with mock.patch.object(backup, "_snapshot_intact", lambda path: path == target):
            try:
                backup.restore_with_safety_copy(ts_of(target), mock.Mock())
                cancelled = False
            except RuntimeError:
                cancelled = True
            check("corrupt safety copy cancels the restore", cancelled and 11 in rows())
            with mock.patch.object(backup, "_integrity_ok", lambda path: False):
                warnings = backup.restore_with_safety_copy(ts_of(target), mock.Mock())
            check(
                "damaged live database can still be restored",
                len(warnings) == 1 and 11 not in rows(),
            )

        print("\nSnapshots failing the integrity check...\n")
        backup.run_snapshot()
        good = {ts_of(p) for p in snaps() if not backup._is_damaged(p)}
        good_uploads = {
            ts for ts in good if uploads_copy(f"ngs_tracker_{ts}.db.gz").exists()
        }

        def fails() -> str:
            execute("INSERT INTO t VALUES (12)")
            try:
                backup.run_snapshot()
            except RuntimeError as exc:
                return str(exc)
            return ""

        last_time.reset_mock()
        with mock.patch.object(backup, "_snapshot_intact", lambda path: False):
            errors = [fails() for _ in range(4)]
        check("failed check is reported", all("integrity check" in e for e in errors))
        check("and waits for the next interval", last_time.call_count == 4)
        now = {ts_of(p) for p in snaps()}
        check("intact snapshots are not pruned for them", good <= now)
        check("only the newest failed one is kept", len(now - good) == 1)
        if backup._RSYNC_AVAILABLE:
            check(
                "the same goes for the uploads",
                {d.name for d in (dest / "uploads").iterdir()}
                == good_uploads | (now - good),
            )
        listed = {s["ts"]: s["integrity"] for s in backup.list_snapshots()}
        check("it is listed as failed", listed[max(now)] == "fail")
        check("the others are listed as ok", all(listed[ts] == "ok" for ts in good))
        check("the next snapshot is written again", backup.run_snapshot()[0])

        # A valid database, but not the one that was saved
        changed = snaps()[0]
        content = gzip.decompress(changed.read_bytes())
        changed.write_bytes(gzip.compress(content, compresslevel=1))
        try:
            backup.restore_with_safety_copy(ts_of(changed), mock.Mock())
            refused = False
        except RuntimeError:
            refused = True
        check("snapshot modified on disk is not restored", refused and 12 in rows())
        intact = [p for p in snaps() if not backup._is_damaged(p)]
        with mock.patch.object(backup, "get_snapshot_keep", lambda: len(intact)):
            backup.run_snapshot()
        check("and does not replace intact ones", all(p.exists() for p in intact))

        bad_target = snaps()[-1]
        bad_target.write_bytes(b"corrupt")
        count = len(snaps())
        try:
            backup.restore_with_safety_copy(ts_of(bad_target), mock.Mock())
            refused = False
        except RuntimeError:
            refused = True
        check(
            "corrupt snapshot is not restored",
            refused and 12 in rows() and len(snaps()) == count,
        )

    print()
    if failed:
        print(f"FAILED: {len(failed)} check(s):")
        for label in failed:
            print(f"  {label}")
        return 1
    print("All snapshot checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
