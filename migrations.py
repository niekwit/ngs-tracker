"""Brings an existing database up to date with the current models."""

import json

from config import sync_from_db
from models import WorkflowRun, db


def upgrade_database() -> None:
    """Add missing tables and columns, and convert data of older versions.

    Needs an app context. Safe to repeat: runs at startup, and after restoring
    a snapshot that may have been made by an older version.
    """
    db.create_all()
    for stmt in [
        "ALTER TABLE workflow_run ADD COLUMN workflow_tag VARCHAR(50) DEFAULT ''",
        "ALTER TABLE attached_file ADD COLUMN parsed_config TEXT",
        "ALTER TABLE workflow_run ADD COLUMN backup_local_path VARCHAR(500) DEFAULT ''",
        "ALTER TABLE workflow_run ADD COLUMN backup_rcs_path VARCHAR(500) DEFAULT ''",
        "ALTER TABLE workflow_run ADD COLUMN backup_rfs_path VARCHAR(500) DEFAULT ''",
        "ALTER TABLE project ADD COLUMN published BOOLEAN DEFAULT 0",
        "ALTER TABLE project ADD COLUMN publication_url VARCHAR(500) DEFAULT ''",
        "ALTER TABLE research_group ADD COLUMN trashed BOOLEAN DEFAULT 0",
        "ALTER TABLE researcher ADD COLUMN trashed BOOLEAN DEFAULT 0",
        "ALTER TABLE project ADD COLUMN trashed BOOLEAN DEFAULT 0",
        "ALTER TABLE workflow_run ADD COLUMN trashed BOOLEAN DEFAULT 0",
        "ALTER TABLE project_script ADD COLUMN trashed BOOLEAN DEFAULT 0",
        "ALTER TABLE workflow_run ADD COLUMN status VARCHAR(20) DEFAULT 'completed'",
        "ALTER TABLE workflow_run ADD COLUMN created_by VARCHAR(100) DEFAULT ''",
        "ALTER TABLE project_script ADD COLUMN created_by VARCHAR(100) DEFAULT ''",
        "ALTER TABLE workflow_run ADD COLUMN tags VARCHAR(500) DEFAULT ''",
        "ALTER TABLE workflow_run ADD COLUMN backups TEXT",
        "ALTER TABLE workflow_run ADD COLUMN workflow_system VARCHAR(20) DEFAULT 'snakemake'",
        "ALTER TABLE workflow_run ADD COLUMN runtime_seconds INTEGER",
        "ALTER TABLE researcher ADD COLUMN slack_user_id VARCHAR(20) DEFAULT ''",
        "ALTER TABLE workflow_run ADD COLUMN shared_storage_path VARCHAR(500) DEFAULT ''",
        "ALTER TABLE project_script ADD COLUMN shared_storage_path VARCHAR(500) DEFAULT ''",
        "ALTER TABLE workflow_run ADD COLUMN crispr_library VARCHAR(200) DEFAULT ''",
        "ALTER TABLE workflow_run ADD COLUMN genome VARCHAR(100) DEFAULT ''",
        "ALTER TABLE workflow_run ADD COLUMN genome_release VARCHAR(50) DEFAULT ''",
        "ALTER TABLE project_script ADD COLUMN version_number INTEGER DEFAULT 1",
    ]:
        try:
            db.session.execute(db.text(stmt))
            db.session.commit()
        except Exception:
            db.session.rollback()

    # One-time migration: copy legacy backup columns into the JSON field
    unmigrated = WorkflowRun.query.filter(WorkflowRun.backups.is_(None)).all()
    for run in unmigrated:
        blist = []
        if run.backup_local:
            blist.append({"location": "Local", "path": run.backup_local_path or ""})
        if run.backup_rcs:
            blist.append({"location": "RCS", "path": run.backup_rcs_path or ""})
        if run.backup_rfs:
            blist.append({"location": "RFS", "path": run.backup_rfs_path or ""})
        run.backups = json.dumps(blist)
    if unmigrated:
        db.session.commit()

    sync_from_db()
