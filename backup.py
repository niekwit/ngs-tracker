import gzip
import hashlib
import json
import logging
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import threading
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path

_log = logging.getLogger("ngs_tracker.backup")

from config import (
    DEFAULT_DB,
    get_last_snapshot_time,
    get_rclone_remote,
    get_snapshot_backup_dir,
    get_snapshot_interval_hours,
    get_snapshot_keep,
    load_settings,
    set_last_snapshot_time,
)

_RSYNC_AVAILABLE = sys.platform == "linux" and bool(shutil.which("rsync"))
_RCLONE_AVAILABLE = bool(shutil.which("rclone"))


# Snapshots and restores can start from the scheduler thread and from web
# requests; they must not overlap. Reentrant, as a restore takes a snapshot.
_snapshot_lock = threading.RLock()


def _serialized(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        with _snapshot_lock:
            return func(*args, **kwargs)

    return wrapper


def _sidecar(gz_path: Path) -> Path:
    return Path(str(gz_path) + ".sha256")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


_INTEGRITY_FAILED = "integrity_check failed"


def _is_damaged(gz_path: Path) -> bool:
    """True if this snapshot failed the integrity check, or changed since.

    Snapshots without a checksum predate these checks and are not judged.
    """
    sidecar = _sidecar(gz_path)
    try:
        return sidecar.exists() and sidecar.read_text().strip() != _sha256(gz_path)
    except OSError as exc:
        _log.warning("Could not check snapshot %s: %s", gz_path.name, exc)
        return False


def _uploads_failed_marker(gz_path: Path) -> Path:
    return Path(str(gz_path) + ".uploads_failed")


def uploads_copy_failed(snapshot_path: str | Path) -> bool:
    """True if this DB snapshot's uploads copy failed or was interrupted."""
    return _uploads_failed_marker(Path(snapshot_path)).exists()


def _uploads_archive(dest_root: Path, ts: str) -> Path:
    """Uploads archive of snapshot ts, on platforms without rsync."""
    return dest_root / f"uploads_{ts}.tar.gz"


def _uploads_copy_exists(gz_path: Path) -> bool:
    dest_root = gz_path.parent.parent
    ts = gz_path.name.replace("ngs_tracker_", "").replace(".db.gz", "")
    if _RSYNC_AVAILABLE:
        return (dest_root / "uploads" / ts).is_dir()
    return _uploads_archive(dest_root, ts).exists()


def _integrity_ok(db_path: Path) -> bool:
    """True if the database passes SQLite's integrity_check."""
    try:
        conn = sqlite3.connect(str(db_path))
        try:
            result = conn.execute("PRAGMA integrity_check").fetchone()
        finally:
            conn.close()
        return bool(result and result[0] == "ok")
    except sqlite3.Error as exc:
        _log.error("Integrity check failed for %s: %s", db_path, exc)
        return False


def _snapshot_intact(gz_path: Path) -> bool:
    """True if the snapshot decompresses to a database that is not corrupt."""
    tmp = gz_path.parent / f"_verify_{gz_path.name}.tmp.db"
    try:
        with gzip.open(gz_path, "rb") as f_in, open(tmp, "wb") as f_out:
            shutil.copyfileobj(f_in, f_out)
        return _integrity_ok(tmp)
    except Exception as exc:
        _log.error("Snapshot integrity check failed for %s: %s", gz_path.name, exc)
        return False
    finally:
        tmp.unlink(missing_ok=True)


def _db_content_hash(db_path: Path) -> str:
    """Hash the logical content (schema + rows) of a SQLite database.

    The .sha256 sidecars cannot be used to detect changes: they cover the .gz
    file, whose header embeds a timestamp and filename.
    """
    h = hashlib.sha256()
    conn = sqlite3.connect(str(db_path))
    # Tag text, to tell it from blobs. Not iterdump(): it cuts text at NULs.
    conn.text_factory = lambda raw: ("text", raw)
    try:
        for row in conn.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
        ):
            h.update(repr(row).encode() + b"\n")
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        ).fetchall()
        for ((_, raw_name),) in tables:
            name = raw_name.decode()
            h.update(f"table {name!r}\n".encode())
            quoted = name.replace('"', '""')
            for row in conn.execute(f'SELECT * FROM "{quoted}"'):
                h.update(repr(row).encode() + b"\n")
    finally:
        conn.close()
    return h.hexdigest()


def _matches_latest_snapshot(new_db: Path, db_dir: Path, storage_path: str) -> bool:
    """True if new_db has the same content as the newest, intact snapshot.

    Any doubt about the newest snapshot (corrupt, unreadable, or its uploads
    copy failed or is missing) returns False, so that a fresh one is written.
    """
    existing = sorted(db_dir.glob("ngs_tracker_*.db.gz"), reverse=True)
    if not existing:
        return False
    latest = existing[0]
    if uploads_copy_failed(latest):
        return False
    if (
        storage_path
        and Path(storage_path).exists()
        and not _uploads_copy_exists(latest)
    ):
        return False

    tmp = db_dir / f"_compare_{latest.name}.tmp.db"
    try:
        sidecar = _sidecar(latest)
        if sidecar.exists() and sidecar.read_text().strip() != _sha256(latest):
            return False
        with gzip.open(latest, "rb") as f_in, open(tmp, "wb") as f_out:
            shutil.copyfileobj(f_in, f_out)
        if not _integrity_ok(tmp):
            return False
        return _db_content_hash(tmp) == _db_content_hash(new_db)
    except Exception as exc:
        _log.warning("Could not compare with snapshot %s: %s", latest.name, exc)
        return False
    finally:
        tmp.unlink(missing_ok=True)


def _verify_and_store(gz_path: Path) -> bool:
    """Write a .sha256 sidecar and verify the snapshot via SQLite integrity_check.

    Returns True if the integrity check passes. A failure is recorded in the
    sidecar, which then never equals the checksum: the snapshot is listed as
    failed and is not trusted. Called once, immediately after the snapshot is
    written.
    """
    digest = _sha256(gz_path)
    _sidecar(gz_path).write_text(digest + "\n")

    ok = _snapshot_intact(gz_path)
    if not ok:
        _log.error("Snapshot %s failed SQLite integrity_check", gz_path.name)
        _sidecar(gz_path).write_text(f"{digest}\n{_INTEGRITY_FAILED}\n")
    return ok


def _next_timestamp(db_dir: Path) -> str:
    """Current time, or just after the newest snapshot if that is later.

    Snapshots are ordered by name, so one made within the same second, or after
    the clock moved back, would otherwise overwrite another or be pruned at once.
    """
    now = datetime.now()
    for path in sorted(db_dir.glob("ngs_tracker_*.db.gz"), reverse=True):
        try:
            newest = datetime.strptime(path.name, "ngs_tracker_%Y%m%d_%H%M%S.db.gz")
        except ValueError:
            continue
        now = max(now, newest + timedelta(seconds=1))
        break
    return now.strftime("%Y%m%d_%H%M%S")


@_serialized
def run_snapshot(
    protect_ts: str | None = None, force: bool = False
) -> tuple[str | None, str | None]:
    """
    Write a timestamped DB snapshot and back up the uploads directory.
    Skipped when the database is unchanged since the newest snapshot. Every
    upload is recorded in the database, so this covers uploads as well.
    On Linux with rsync: incremental hardlink snapshot per timestamp.
    Otherwise: a tar.gz archive, of which only the newest is kept.
    protect_ts: timestamp of a snapshot that must survive pruning.
    force: write a snapshot even if the database is unchanged, and accept one
    that fails the integrity check.
    Returns (db_snapshot_path, rclone_error) where db_snapshot_path is None
    when the snapshot was skipped, and rclone_error is None when rclone is not
    configured or succeeded, or an error string on failure.
    Raises RuntimeError if the snapshot fails the integrity check. It is still
    saved, marked as failed, but never at the cost of an intact snapshot.
    """
    backup_dir = get_snapshot_backup_dir()
    if not backup_dir:
        raise ValueError("No snapshot backup directory configured.")

    settings = load_settings()
    db_path = settings.get("db_path") or str(DEFAULT_DB)
    storage_path = settings.get("storage_path", "")

    dest_root = Path(backup_dir)
    db_dir = dest_root / "db"
    db_dir.mkdir(parents=True, exist_ok=True)

    ts = _next_timestamp(db_dir)

    # DB snapshot — SQLite online backup API + gzip
    tmp_db = db_dir / f"ngs_tracker_{ts}.db"
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(str(tmp_db))
    with dst:
        src.backup(dst)
    src.close()
    dst.close()

    if not force and _matches_latest_snapshot(tmp_db, db_dir, storage_path):
        tmp_db.unlink()
        _log.info("Database unchanged since the last snapshot; skipping.")
        # Still prune and sync, so that a lowered keep limit is applied and an
        # earlier failed sync is retried
        _prune_snapshots(dest_root, protect_ts)
        rclone_error = _sync_to_remote(dest_root)
        set_last_snapshot_time(datetime.now().strftime("%Y-%m-%d %H:%M"))
        return None, rclone_error

    snapshot_gz = db_dir / f"ngs_tracker_{ts}.db.gz"
    copy_uploads = bool(storage_path) and Path(storage_path).exists()
    if copy_uploads:
        # Cleared once the uploads are copied, so that a failed or interrupted
        # copy is never mistaken for a complete one
        _uploads_failed_marker(snapshot_gz).touch()
    with (
        open(tmp_db, "rb") as f_in,
        gzip.open(snapshot_gz, "wb", compresslevel=6) as f_out,
    ):
        shutil.copyfileobj(f_in, f_out)
    tmp_db.unlink()

    intact = _verify_and_store(snapshot_gz)

    # Uploads backup — failures are non-fatal so the DB snapshot is always recorded
    if copy_uploads:
        try:
            if _RSYNC_AVAILABLE:
                _rsync_uploads(storage_path, dest_root, ts)
            else:
                # Only give the archive its final name once it is complete
                tmp_gz = dest_root / "_uploads.tmp.tar.gz"
                try:
                    with tarfile.open(tmp_gz, "w:gz", compresslevel=6) as tar:
                        tar.add(storage_path, arcname=".")
                    tmp_gz.replace(_uploads_archive(dest_root, ts))
                    # Shared archive of older versions, now superseded
                    (dest_root / "uploads.tar.gz").unlink(missing_ok=True)
                finally:
                    tmp_gz.unlink(missing_ok=True)
            _uploads_failed_marker(snapshot_gz).unlink(missing_ok=True)
        except Exception as exc:
            _log.warning("Uploads backup failed (DB snapshot still saved): %s", exc)

    _prune_snapshots(dest_root, protect_ts)
    rclone_error = _sync_to_remote(dest_root)

    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    set_last_snapshot_time(now)
    if not intact and not force:
        cause = (
            "The live database is fine, so check the backup disk"
            if _integrity_ok(Path(db_path))
            else "The live database is damaged too, so restore an earlier snapshot"
        )
        raise RuntimeError(
            f"{snapshot_gz.name} failed the SQLite integrity check and may not be "
            f"restorable. {cause}."
        )
    return str(snapshot_gz), rclone_error


def _rsync_uploads(storage_path: str, dest_root: Path, ts: str) -> None:
    uploads_dir = dest_root / "uploads"
    new_snap = uploads_dir / ts
    new_snap.mkdir(parents=True, exist_ok=True)

    # Find the most recent previous snapshot for --link-dest
    existing = sorted(
        [d for d in uploads_dir.iterdir() if d.is_dir() and d.name != ts],
        reverse=True,
    )

    cmd = ["rsync", "-a", "--delete"]
    if existing:
        cmd += [f"--link-dest={existing[0]}"]
    cmd += [storage_path.rstrip("/") + "/", str(new_snap) + "/"]
    subprocess.run(cmd, check=True)


def _sync_to_remote(dest_root: Path) -> str | None:
    """Mirror the backup dir to the configured remote, if any.

    Failures are non-fatal: returns the error string, or None.
    """
    remote = get_rclone_remote()
    if not remote:
        return None
    try:
        _rclone_sync(dest_root, remote)
    except Exception as exc:
        _log.warning(
            "rclone sync to %s failed (local snapshots unaffected): %s", remote, exc
        )
        return str(exc)
    return None


def _rclone_sync(local_dir: Path, remote: str) -> None:
    """Mirror the entire local backup directory to an rclone remote path."""
    if not _RCLONE_AVAILABLE:
        raise RuntimeError("rclone is not installed or not in PATH.")
    subprocess.run(
        [
            "rclone",
            "sync",
            str(local_dir) + "/",
            remote.rstrip("/") + "/",
            "--fast-list",
            "--transfers=4",
        ],
        check=True,
        timeout=600,
    )


def _expired(names: list[str], failed: list[str], protect_ts: str | None) -> list[str]:
    """Timestamps beyond the keep limit, given all of them.

    Damaged snapshots (see _is_damaged) don't count towards the limit, so
    they never replace an intact one. Only the newest of them is kept.
    """
    intact = sorted((ts for ts in names if ts not in failed), reverse=True)
    damaged = sorted((ts for ts in names if ts in failed), reverse=True)
    old = intact[get_snapshot_keep() :] + damaged[1:]
    return [ts for ts in old if ts != protect_ts]


def _prune_snapshots(dest_root: Path, protect_ts: str | None = None) -> None:
    db_dir = dest_root / "db"
    snapshots = {
        p.name[len("ngs_tracker_") : -len(".db.gz")]: p
        for p in db_dir.glob("ngs_tracker_*.db.gz")
    }
    failed = [ts for ts, p in snapshots.items() if _is_damaged(p)]
    for ts in _expired(list(snapshots), failed, protect_ts):
        old = snapshots[ts]
        old.unlink(missing_ok=True)
        _sidecar(old).unlink(missing_ok=True)
        _uploads_failed_marker(old).unlink(missing_ok=True)

    uploads_dir = dest_root / "uploads"
    if _RSYNC_AVAILABLE:
        if uploads_dir.exists():
            names = [d.name for d in uploads_dir.iterdir() if d.is_dir()]
            for ts in _expired(names, failed, protect_ts):
                shutil.rmtree(str(uploads_dir / ts), ignore_errors=True)
        return
    # Full archives, not hardlinks: keep only the newest to limit disk use
    for old in sorted(dest_root.glob("uploads_*.tar.gz"), reverse=True)[1:]:
        if not protect_ts or old != _uploads_archive(dest_root, protect_ts):
            old.unlink(missing_ok=True)


def _meta_path(backup_dir: str) -> Path:
    return Path(backup_dir) / "db" / "snapshots_meta.json"


def _load_meta(backup_dir: str) -> dict:
    p = _meta_path(backup_dir)
    if p.exists():
        try:
            return json.loads(p.read_text())
        except Exception:
            pass
    return {}


def _save_meta(backup_dir: str, meta: dict) -> None:
    p = _meta_path(backup_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(meta, indent=2))


def set_snapshot_comment(ts: str, comment: str) -> None:
    backup_dir = get_snapshot_backup_dir()
    if not backup_dir:
        return
    meta = _load_meta(backup_dir)
    meta[ts] = comment.strip()
    _save_meta(backup_dir, meta)


def list_snapshots() -> list[dict]:
    """Return available snapshots, newest first, with metadata."""
    backup_dir = get_snapshot_backup_dir()
    if not backup_dir:
        return []
    dest_root = Path(backup_dir)
    db_dir = dest_root / "db"
    if not db_dir.exists():
        return []

    meta = _load_meta(backup_dir)

    result = []
    for f in sorted(db_dir.glob("ngs_tracker_*.db.gz"), reverse=True):
        ts = f.name.replace("ngs_tracker_", "").replace(".db.gz", "")
        try:
            label = datetime.strptime(ts, "%Y%m%d_%H%M%S").strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            label = ts
        has_uploads = _uploads_copy_exists(f) and not uploads_copy_failed(f)

        sc = _sidecar(f)
        if sc.exists():
            try:
                stored = sc.read_text().strip()
                actual = _sha256(f)
                integrity = "ok" if actual == stored else "fail"
            except Exception:
                integrity = "error"
        else:
            integrity = "unverified"

        result.append(
            {
                "ts": ts,
                "label": label,
                "has_uploads": has_uploads,
                "comment": meta.get(ts, ""),
                "integrity": integrity,
            }
        )
    return result


@_serialized
def restore_snapshot(ts: str, engine) -> bool:
    """
    Restore DB and uploads from snapshot timestamp ts.
    engine is the SQLAlchemy engine (db.engine) — its pool is disposed
    before the DB file is overwritten.
    Returns False if uploads were left as they are because the snapshot has no
    complete uploads copy: restoring a partial one would delete live files.
    """
    backup_dir = get_snapshot_backup_dir()
    if not backup_dir:
        raise ValueError("No backup directory configured.")

    settings = load_settings()
    db_path = settings.get("db_path") or str(DEFAULT_DB)
    storage_path = settings.get("storage_path", "")
    dest_root = Path(backup_dir)

    # Restore DB
    snap_gz = dest_root / "db" / f"ngs_tracker_{ts}.db.gz"
    if not snap_gz.exists():
        raise FileNotFoundError(f"DB snapshot for {ts} not found.")

    tmp = snap_gz.parent / f"_restore_{ts}.db"
    try:
        with gzip.open(snap_gz, "rb") as f_in, open(tmp, "wb") as f_out:
            shutil.copyfileobj(f_in, f_out)
        engine.dispose()
        src = sqlite3.connect(str(tmp))
        dst = sqlite3.connect(db_path)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
    finally:
        tmp.unlink(missing_ok=True)

    if storage_path and (
        uploads_copy_failed(snap_gz) or not _uploads_copy_exists(snap_gz)
    ):
        _log.warning("No complete uploads copy in snapshot %s; not restored", ts)
        return False

    # Restore uploads
    if storage_path:
        if _RSYNC_AVAILABLE:
            snap_uploads = dest_root / "uploads" / ts
            if snap_uploads.exists():
                Path(storage_path).mkdir(parents=True, exist_ok=True)
                subprocess.run(
                    [
                        "rsync",
                        "-a",
                        "--delete",
                        str(snap_uploads).rstrip("/") + "/",
                        storage_path.rstrip("/") + "/",
                    ],
                    check=True,
                )
        else:
            Path(storage_path).mkdir(parents=True, exist_ok=True)
            with tarfile.open(_uploads_archive(dest_root, ts), "r:gz") as tar:
                tar.extractall(storage_path)
    return True


@_serialized
def restore_with_safety_copy(ts: str, engine) -> list[str]:
    """
    Snapshot the current state, then restore snapshot ts.
    Raises before changing anything if the snapshot is corrupt, or if the
    current state could not be saved.
    Returns warnings to show to the user.
    """
    backup_dir = get_snapshot_backup_dir()
    target = Path(backup_dir) / "db" / f"ngs_tracker_{ts}.db.gz"
    if backup_dir and target.exists():
        if _is_damaged(target) or not _snapshot_intact(target):
            raise RuntimeError(
                "this snapshot is damaged, or was modified after it was made, so "
                "nothing was changed."
            )

    # Forced, because files added directly to the storage directory are not in
    # the database but would be deleted by the restore.
    safety, _ = run_snapshot(protect_ts=ts, force=True)
    if uploads_copy_failed(safety):
        raise RuntimeError(
            "the current uploads could not be saved first, so nothing was changed. "
            "Check the application log."
        )
    warnings = []
    if not _snapshot_intact(Path(safety)):
        live = Path(load_settings().get("db_path") or str(DEFAULT_DB))
        if _integrity_ok(live):
            raise RuntimeError(
                "the safety snapshot is corrupt, so nothing was changed. "
                "Check the application log."
            )
        # A damaged live database is a reason to restore, so don't block it
        warnings.append(
            "The previous database was damaged, so the safety snapshot of it is too."
        )
    if not restore_snapshot(ts, engine):
        warnings.append(
            "Only the database was restored: this snapshot has no complete uploads "
            "copy, so the current uploads were left as they are."
        )
    return warnings


def is_snapshot_due() -> bool:
    hours = get_snapshot_interval_hours()
    if hours <= 0 or not get_snapshot_backup_dir():
        return False
    last = get_last_snapshot_time()
    if not last:
        return True
    try:
        last_dt = datetime.strptime(last, "%Y-%m-%d %H:%M")
    except ValueError:
        return True
    return (datetime.now() - last_dt).total_seconds() >= hours * 3600
