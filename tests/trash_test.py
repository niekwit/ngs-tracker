"""
Checks that trashed records are hidden everywhere, and that permanent deletion
removes their files. Run directly: python tests/trash_test.py

Uses a temporary home directory, database and storage directory — never touches
ngs_tracker.db or ~/.ngs-tracker.
"""

import io
import json
import os
import sys
import tempfile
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


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ngs-tracker-trash-test-"))
    os.environ["HOME"] = os.environ["USERPROFILE"] = str(tmp)
    for var in ("NGS_DB_PATH", "NGS_STORAGE_PATH", "NGS_SNAPSHOT_DIR"):
        os.environ.pop(var, None)
    store = tmp / "store"
    settings_file = tmp / ".ngs-tracker" / "settings.json"
    settings_file.parent.mkdir()
    settings = {
        "db_path": str(tmp / "test.db"),
        "storage_path": str(store),
        "api_key": "KEY",
    }
    settings_file.write_text(json.dumps(settings))

    sys.path.insert(0, str(REPO))
    from app import app
    from helpers import _total_file_size
    from models import Project, ResearchGroup, Researcher, Sample, WorkflowRun, db

    client = app.test_client()
    key = {"X-Api-Key": "KEY"}

    def add_records(n: int) -> dict:
        """One group > researcher > project with a run, a sample and a script."""
        with app.app_context():
            group = ResearchGroup(name=f"Group{n}")
            researcher = Researcher(name=f"Researcher{n}", group=group)
            project = Project(name=f"Project{n}", researcher=researcher)
            run = WorkflowRun(
                project=project,
                workflow_name=f"needle-run{n}",
                notes="needle",
                runtime_seconds=60,
                backups="[]",
            )
            db.session.add_all([run, Sample(project=project, name=f"needle-sample{n}")])
            db.session.commit()
            ids = dict(
                group=group.id, researcher=researcher.id, project=project.id, run=run.id
            )

        def upload(url, name, content=b"a,b\n1,2\n", **data):
            client.post(url, data={"file": (io.BytesIO(content), name), **data})

        upload(f"/runs/{ids['run']}/upload", "results.txt", file_type="results")
        upload(f"/runs/{ids['run']}/samples/upload", "sheet.csv")
        for version in (b"v1", b"v2"):
            upload(
                f"/projects/{ids['project']}/scripts/upload", f"needle{n}.py", version
            )
        with app.app_context():
            ids["script"] = db.session.get(Project, ids["project"]).scripts[0].id
        upload(f"/scripts/{ids['script']}/outputs/upload", "out.txt")
        return ids

    def files() -> list[str]:
        return sorted(p.name.split("_", 1)[-1] for p in store.rglob("*") if p.is_file())

    print("\nHiding what is below a trashed record...\n")
    ids = add_records(1)
    expected = ["needle1.py", "needle1.py", "out.txt", "results.txt", "sheet.csv"]
    check("test files are stored", files() == expected, files())

    def file_size() -> int:
        with app.app_context():
            return _total_file_size()

    def visible() -> dict:
        def text(url):
            return client.get(url).get_data(as_text=True)

        # Rendered by index() as JSON for the chart
        charts = text("/")
        search = text("/search?q=needle")
        runs = text("/runs")
        return {
            "run list": "needle-run1" in runs,
            "script list": "needle1.py" in runs,
            "dashboard": "needle-run1" in text("/"),
            "file chart (runs)": '"Results": 1' in charts,
            "file chart (scripts)": '"Scripts": 1' in charts,
            "file chart (outputs)": '"Script Outputs": 1' in charts,
            "file size": file_size() > 0,
            "statistics": "needle-run1" in text("/stats"),
            "API": bool(client.get("/api/runs", headers=key).json),
            "search (runs)": "needle-run1" in search,
            "search (samples)": "needle-sample1" in search,
            "search (scripts)": "needle1.py" in search,
        }

    check("everything is visible at first", all(visible().values()), visible())
    for kind in ("project", "researcher", "group"):
        client.post(f"/{kind}s/{ids[kind]}/delete")
        still = [k for k, v in visible().items() if v]
        check(f"hidden with a trashed {kind}", not still, still)
        if kind == "project":
            resp = client.post(
                "/api/runs",
                headers=key,
                json={"project_id": ids["project"], "workflow_name": "wf"},
            )
            check("API refuses a run for a trashed project", resp.status_code == 404)
        client.post(f"/trash/{kind}/{ids[kind]}/restore")
        check(f"back after restoring the {kind}", all(visible().values()), visible())

    client.post(f"/runs/{ids['run']}/delete")
    client.post(f"/projects/{ids['project']}/delete")
    page = client.post(
        f"/trash/run/{ids['run']}/restore", follow_redirects=True
    ).get_data(as_text=True)
    check("restoring below a trashed record gives a hint", "stays hidden until" in page)
    client.post(f"/trash/project/{ids['project']}/restore")

    print("\nPermanent deletion...\n")
    client.post(f"/scripts/{ids['script']}/delete")
    client.post(f"/trash/script/{ids['script']}/delete")
    check("script", files() == ["results.txt", "sheet.csv"], files())
    client.post(f"/runs/{ids['run']}/delete")
    client.post(f"/trash/run/{ids['run']}/delete")
    check("run", files() == [], files())
    for n, kind in enumerate(("project", "researcher", "group"), start=2):
        ids = add_records(n)
        client.post(f"/{kind}s/{ids[kind]}/delete")
        client.post("/trash/empty")
        check(f"{kind} (empty trash)", files() == [], files())

    # Another machine, where the same storage directory is mounted elsewhere
    ids = add_records(9)
    kept = add_records(10)
    store = store.rename(tmp / "elsewhere")
    settings["storage_path"] = str(store)
    settings_file.write_text(json.dumps(settings))
    resp = client.get(f"/scripts/{kept['script']}/download")
    check("moved script can be downloaded", resp.data == b"v2", resp.status_code)
    client.post(f"/groups/{ids['group']}/delete")
    client.post("/trash/empty")
    left = files()
    check(
        "files on a moved storage path are deleted, others are kept",
        len(left) == 5 and "needle9.py" not in left,
        left,
    )

    print()
    if failed:
        print(f"FAILED: {len(failed)} check(s):")
        for label in failed:
            print(f"  {label}")
        return 1
    print("All trash checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
