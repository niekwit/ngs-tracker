import gzip
import hashlib
import json
import logging
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from datetime import datetime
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


def _sidecar(gz_path: Path) -> Path:
    return Path(str(gz_path) + ".sha256")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _uploads_failed_marker(gz_path: Path) -> Path:
    return Path(str(gz_path) + ".uploads_failed")


def uploads_copy_failed(snapshot_path: str | Path) -> bool:
    """True if this DB snapshot's uploads copy failed or was interrupted."""
    return _uploads_failed_marker(Path(snapshot_path)).exists()


def _uploads_copy_exists(gz_path: Path) -> bool:
    dest_root = gz_path.parent.parent
    if _RSYNC_AVAILABLE:
        ts = gz_path.name.replace("ngs_tracker_", "").replace(".db.gz", "")
        return (dest_root / "uploads" / ts).is_dir()
    return (dest_root / "uploads.tar.gz").exists()


def _db_content_hash(db_path: Path) -> str:
    """Hash the logical content (schema + rows) of a SQLite database.

    The .sha256 sidecars cannot be used to detect changes: they cover the .gz
    file, whose header embeds a timestamp and filename.
    """
    h = hashlib.sha256()
    conn = sqlite3.connect(str(db_path))
    try:
        for statement in conn.iterdump():
            h.update(statement.encode("utf-8", "surrogatepass"))
            h.update(b"\n")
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
        conn = sqlite3.connect(str(tmp))
        try:
            result = conn.execute("PRAGMA integrity_check").fetchone()
        finally:
            conn.close()
        if not result or result[0] != "ok":
            return False
        return _db_content_hash(tmp) == _db_content_hash(new_db)
    except Exception as exc:
        _log.warning("Could not compare with snapshot %s: %s", latest.name, exc)
        return False
    finally:
        tmp.unlink(missing_ok=True)


def _verify_and_store(gz_path: Path) -> bool:
    """Write a .sha256 sidecar and verify the snapshot via SQLite integrity_check.

    Returns True if the integrity check passes. Called once, immediately after
    the snapshot is written.
    """
    digest = _sha256(gz_path)
    _sidecar(gz_path).write_text(digest + "\n")

    tmp = gz_path.parent / f"_verify_{gz_path.name}.tmp.db"
    ok = False
    try:
        with gzip.open(gz_path, "rb") as f_in, open(tmp, "wb") as f_out:
            shutil.copyfileobj(f_in, f_out)
        conn = sqlite3.connect(str(tmp))
        result = conn.execute("PRAGMA integrity_check").fetchone()
        conn.close()
        ok = bool(result and result[0] == "ok")
    except Exception as exc:
        _log.error("Snapshot integrity check failed for %s: %s", gz_path.name, exc)
    finally:
        tmp.unlink(missing_ok=True)

    if not ok:
        _log.error("Snapshot %s failed SQLite integrity_check", gz_path.name)
    return ok


def run_snapshot(
    protect_ts: str | None = None, force: bool = False
) -> tuple[str | None, str | None]:
    """
    Write a timestamped DB snapshot and back up the uploads directory.
    Skipped when the database is unchanged since the newest snapshot. Every
    upload is recorded in the database, so this covers uploads as well.
    On Linux with rsync: incremental hardlink snapshot per timestamp.
    Otherwise: single overwritten tar.gz archive.
    protect_ts: timestamp of a snapshot that must survive pruning.
    force: write a snapshot even if the database is unchanged.
    Returns (db_snapshot_path, rclone_error) where db_snapshot_path is None
    when the snapshot was skipped, and rclone_error is None when rclone is not
    configured or succeeded, or an error string on failure.
    """
    backup_dir = get_snapshot_backup_dir()
    if not backup_dir:
        raise ValueError("No snapshot backup directory configured.")

    settings = load_settings()
    db_path = settings.get("db_path") or str(DEFAULT_DB)
    storage_path = settings.get("storage_path", "")

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest_root = Path(backup_dir)
    db_dir = dest_root / "db"
    db_dir.mkdir(parents=True, exist_ok=True)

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

    _verify_and_store(snapshot_gz)

    # Uploads backup — failures are non-fatal so the DB snapshot is always recorded
    if copy_uploads:
        try:
            if _RSYNC_AVAILABLE:
                _rsync_uploads(storage_path, dest_root, ts)
            else:
                uploads_gz = dest_root / "uploads.tar.gz"
                # Replace the shared archive only once the new one is complete
                tmp_gz = dest_root / "_uploads.tmp.tar.gz"
                try:
                    with tarfile.open(tmp_gz, "w:gz", compresslevel=6) as tar:
                        tar.add(storage_path, arcname="uploads")
                    tmp_gz.replace(uploads_gz)
                finally:
                    tmp_gz.unlink(missing_ok=True)
            _uploads_failed_marker(snapshot_gz).unlink(missing_ok=True)
        except Exception as exc:
            _log.warning("Uploads backup failed (DB snapshot still saved): %s", exc)

    _prune_snapshots(dest_root, protect_ts)
    rclone_error = _sync_to_remote(dest_root)

    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    set_last_snapshot_time(now)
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


def _prune_snapshots(dest_root: Path, protect_ts: str | None = None) -> None:
    _prune_db_snapshots(dest_root / "db", protect_ts)
    uploads_dir = dest_root / "uploads"
    if _RSYNC_AVAILABLE and uploads_dir.exists():
        _prune_upload_snapshots(uploads_dir, protect_ts)


def _prune_db_snapshots(db_dir: Path, protect_ts: str | None = None) -> None:
    keep = get_snapshot_keep()
    for old in sorted(db_dir.glob("ngs_tracker_*.db.gz"), reverse=True)[keep:]:
        if protect_ts and old.name == f"ngs_tracker_{protect_ts}.db.gz":
            continue
        old.unlink(missing_ok=True)
        _sidecar(old).unlink(missing_ok=True)
        _uploads_failed_marker(old).unlink(missing_ok=True)


def _prune_upload_snapshots(uploads_dir: Path, protect_ts: str | None = None) -> None:
    keep = get_snapshot_keep()
    snaps = sorted([d for d in uploads_dir.iterdir() if d.is_dir()], reverse=True)
    for old in snaps[keep:]:
        if old.name == protect_ts:
            continue
        shutil.rmtree(str(old), ignore_errors=True)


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

    uploads_dir = dest_root / "uploads"
    upload_tss = (
        {d.name for d in uploads_dir.iterdir() if d.is_dir()}
        if uploads_dir.exists()
        else set()
    )
    # Non-rsync: single tar.gz counts as uploads for every snapshot
    uploads_tar = (dest_root / "uploads.tar.gz").exists()

    meta = _load_meta(backup_dir)

    result = []
    for f in sorted(db_dir.glob("ngs_tracker_*.db.gz"), reverse=True):
        ts = f.name.replace("ngs_tracker_", "").replace(".db.gz", "")
        try:
            label = datetime.strptime(ts, "%Y%m%d_%H%M%S").strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            label = ts
        has_uploads = (ts in upload_tss or uploads_tar) and not uploads_copy_failed(f)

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
            uploads_tar = dest_root / "uploads.tar.gz"
            if uploads_tar.exists():
                parent = Path(storage_path).parent
                with tarfile.open(uploads_tar, "r:gz") as tar:
                    tar.extractall(str(parent))
    return True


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
