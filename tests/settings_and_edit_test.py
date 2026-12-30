"""
Checks that saving a form does not lose data the user did not change.
Run directly: python tests/settings_and_edit_test.py

Uses a temporary home directory, database and storage directory — never touches
ngs_tracker.db or ~/.ngs-tracker/settings.json.
"""

import json
import os
import sys
import tempfile
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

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


class FormFields(HTMLParser):
    """Collects what a browser would submit for an untouched POST form."""

    def __init__(self):
        super().__init__()
        self.in_form = False
        self.fields: list[tuple[str, str]] = []
        self.select = None  # (name, disabled, first value, selected value)
        self.textarea = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.in_form = a.get("method", "").upper() == "POST"
        if not self.in_form:
            return
        if tag == "select":
            self.select = [a.get("name"), "disabled" in a, None, None]
        elif tag == "option" and self.select:
            if self.select[2] is None:
                self.select[2] = a.get("value", "")
            if "selected" in a:
                self.select[3] = a.get("value", "")
        elif tag == "textarea":
            self.textarea = [a.get("name"), ""]
        elif tag == "input" and a.get("name") and "disabled" not in a:
            if a.get("type") != "checkbox" or "checked" in a:
                self.fields.append((a["name"], a.get("value", "")))

    def handle_data(self, data):
        if self.textarea:
            self.textarea[1] += data

    def handle_endtag(self, tag):
        if tag == "form":
            self.in_form = False
        elif tag == "select" and self.select:
            name, disabled, first, selected = self.select
            if name and not disabled:
                self.fields.append((name, selected if selected is not None else first))
            self.select = None
        elif tag == "textarea" and self.textarea:
            self.fields.append(tuple(self.textarea))
            self.textarea = None


def form_data(html: str) -> dict:
    parser = FormFields()
    parser.feed(html)
    data: dict = {}
    for name, value in parser.fields:
        data.setdefault(name, []).append(value)
    return data


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ngs-tracker-edit-test-"))
    os.environ["HOME"] = os.environ["USERPROFILE"] = str(tmp)
    for var in ("NGS_DB_PATH", "NGS_STORAGE_PATH", "NGS_SNAPSHOT_DIR"):
        os.environ.pop(var, None)
    settings_file = tmp / ".ngs-tracker" / "settings.json"
    settings_file.parent.mkdir()
    original = {
        "db_path": str(tmp / "test.db"),
        "storage_path": str(tmp / "store"),
        "api_key": "KEY",
        "slack_token": "TOKEN",
        "users": ["user"],
        "current_user": "user",
        "backup_locations": [
            {"name": "NAS", "type": "remote", "base_path": "/new/base"},
            {"name": "Disk", "type": "local", "base_path": "/disk"},
        ],
    }
    settings_file.write_text(json.dumps(original))

    sys.path.insert(0, str(REPO))
    from app import app
    from models import Project, ResearchGroup, Researcher, WorkflowRun, db

    client = app.test_client()

    print("\nStorage settings...\n")
    new_store = str(tmp / "store2")
    client.post(
        "/setup", data={"storage_path": new_store, "db_path": str(tmp / "test.db")}
    )
    saved = json.loads(settings_file.read_text())
    check("storage path is updated", saved.get("storage_path") == new_store)
    lost = [k for k, v in original.items() if k != "storage_path" and saved.get(k) != v]
    check("all other settings are kept", not lost, lost)

    print("\nSaving an unchanged run...\n")
    backups = [
        {"location": "NAS", "path": "/old/base/run1"},
        {"location": "Disk", "path": "/disk2/run1"},
        {"location": "Retired", "path": "/retired/run1"},
    ]
    fields = dict(
        workflow_name="no-longer-listed",
        workflow_tag="v9.9",
        workflow_system="nextflow",
        run_date=datetime(2026, 1, 2, 9, 30),
        status="failed",
        description="desc",
        notes="line 1\nline 2",
        tags="tag-a, tag-b",
        crispr_library="Unlisted library",
        genome="hg38",
        genome_release="109",
        shared_storage_path="/shared",
        runtime_seconds=5,
    )
    with app.app_context():
        group = ResearchGroup(name="G")
        researcher = Researcher(name="R", group=group)
        project = Project(name="P", researcher=researcher)
        run = WorkflowRun(project=project, backups=json.dumps(backups), **fields)
        db.session.add(run)
        db.session.commit()
        rid = run.id

    def stored():
        with app.app_context():
            run = db.session.get(WorkflowRun, rid)
            return {k: getattr(run, k) for k in fields} | {"backups": run.backups_list}

    def edit(**changes):
        data = form_data(client.get(f"/runs/{rid}/edit").get_data(as_text=True))
        data.update(changes)
        data = {k: v for k, v in data.items() if v is not None}
        return client.post(f"/runs/{rid}/edit", data=data)

    check("form is accepted", edit().status_code == 302)
    after = stored()
    for key, value in fields.items():
        got = after[key]
        if key == "notes":
            got = got.replace("\r\n", "\n")
        check(f"{key} is kept", got == value, got)
    check("backup records are kept", after["backups"] == backups, after["backups"])

    edit(workflow_tag=None)
    check(
        "tag is kept if its list was still loading", stored()["workflow_tag"] == "v9.9"
    )

    print("\nChanges still apply...\n")
    edit(run_date="2026-02-03", workflow_tag="", crispr_library="")
    after = stored()
    check("date can be changed", after["run_date"] == datetime(2026, 2, 3))
    check("tag can be cleared", after["workflow_tag"] == "")
    check("library can be cleared", after["crispr_library"] == "")
    edit(backup_loc=["NAS"], backup_path_NAS="run2")
    check(
        "backup path is updated, unticked locations are removed",
        stored()["backups"] == [{"location": "NAS", "path": "/new/base/run2"}],
        stored()["backups"],
    )
    edit(workflow_tag="v1")
    edit(workflow_name="atac-seq", workflow_tag=None)
    after = stored()
    check("changing the workflow drops the old tag", after["workflow_tag"] == "")
    check("and updates the system", after["workflow_system"] == "snakemake")

    print()
    if failed:
        print(f"FAILED: {len(failed)} check(s):")
        for f in failed:
            print(f"  {f}")
        return 1
    print("All settings and edit checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
