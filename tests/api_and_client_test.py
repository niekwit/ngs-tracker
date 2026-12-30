"""
Checks for validation in the runs API and for the Snakemake client.
Run directly: python tests/api_and_client_test.py

Uses a temporary home directory, database and storage directory — never touches
ngs_tracker.db or ~/.ngs-tracker.
"""

import json
import os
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


STAMPS = "[Fri Dec 12 11:36:18 2025]\n{}[Fri Dec 12 11:38:18 2025]\n"
LOGS = {
    "finished": STAMPS.format("Finished job 1.\n"),
    "first job failed": STAMPS.format("Error in rule align:\n    jobid: 1\n"),
    "dry-run": STAMPS.format("This was a dry-run (flag -n).\n"),
}


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ngs-tracker-api-test-"))
    os.environ["HOME"] = os.environ["USERPROFILE"] = str(tmp)
    for var in ("NGS_DB_PATH", "NGS_STORAGE_PATH", "NGS_SNAPSHOT_DIR"):
        os.environ.pop(var, None)
    os.environ["NGS_TRACKER_KEY"] = "KEY"
    settings_file = tmp / ".ngs-tracker" / "settings.json"
    settings_file.parent.mkdir()
    settings_file.write_text(
        json.dumps(
            {
                "db_path": str(tmp / "test.db"),
                "storage_path": str(tmp / "store"),
                "api_key": "KEY",
            }
        )
    )

    sys.path.insert(0, str(REPO))
    from app import app
    from models import Project, ResearchGroup, Researcher, WorkflowRun, db
    from ngs_tracker import client as ngs

    # Report a crash as a 500 response, as in the running app
    app.config["PROPAGATE_EXCEPTIONS"] = False
    app.logger.disabled = True
    web = app.test_client()
    key = {"X-Api-Key": "KEY"}

    with app.app_context():
        researcher = Researcher(name="R", group=ResearchGroup(name="G"))
        db.session.add(Project(name="P", researcher=researcher))
        db.session.commit()

    def create(**data):
        return web.post("/api/runs", headers=key, json={"project_id": 1, **data})

    def update(**data):
        return web.patch("/api/runs/1", headers=key, json=data)

    print("\nValid input...\n")
    resp = create(
        workflow_name="wf",
        workflow_tag=1.2,
        tags=["a", 2],
        backups=[{"location": "RCS"}],
        runtime_seconds="90",
    )
    check("run is created", resp.status_code == 201, resp.text)
    run = resp.json
    check("numbers are accepted as text", run["workflow_tag"] == "1.2", run)
    check("tags are stored", run["tags"] == ["a", "2"], run["tags"])
    check("path is optional", run["backups"] == [{"location": "RCS", "path": ""}])
    check("runtime is stored", run["runtime_seconds"] == 90)
    check("missing name is accepted", create().status_code == 201)
    check("null is an empty value", create(workflow_name=None).status_code == 201)

    check(
        "runtime is updated", update(runtime_seconds=120).json["runtime_seconds"] == 120
    )
    check("and kept by other updates", update(notes="n").json["runtime_seconds"] == 120)
    check(
        "and cleared by null",
        update(runtime_seconds=None).json["runtime_seconds"] is None,
    )
    backup = {"location": "RCS", "path": "/x"}
    check("backups are updated", update(backups=[backup]).json["backups"] == [backup])

    print("\nInvalid input...\n")
    before = web.get("/api/runs/1", headers=key).json
    for label, data in {
        "backups as names": {"backups": ["RCS"]},
        "backups as object": {"backups": {"location": "RCS"}},
        "backup without location": {"backups": [{"path": "/x"}]},
        "backup path as list": {"backups": [{"location": "RCS", "path": ["/x"]}]},
        "tags as object": {"tags": {"a": 1}},
        "nested tags": {"tags": [["a"]]},
        "notes as list": {"notes": ["a"]},
        "unknown status": {"status": "done"},
        "status as list": {"status": ["failed"]},
        "runtime as text": {"runtime_seconds": "long"},
        "negative runtime": {"runtime_seconds": -1},
        "negative fraction": {"runtime_seconds": -0.5},
        "NaN runtime": {"runtime_seconds": "nan"},
    }.items():
        codes = (create(**data).status_code, update(**data).status_code)
        check(f"{label} is refused", codes == (400, 400), codes)
    for method in (web.post, web.patch):
        url = "/api/runs" if method == web.post else "/api/runs/1"
        code = method(url, headers=key, json=[1]).status_code
        check(f"list as body is refused ({url})", code == 400, code)
        for body in ("{broken", "null", "text"):
            code = method(url, headers=key, data=body).status_code
            check(f"{body!r} as body is refused ({url})", code == 400, code)
    code = web.patch("/api/runs/1", headers=key).status_code
    check("empty body changes nothing", code == 200, code)
    check("nothing changed", web.get("/api/runs/1", headers=key).json == before)

    print("\nMalformed records from before the validation...\n")
    for stored in ('["RCS"]', '[{"path": "/x"}]', '{"a": 1}', "null", "5", "broken"):
        with app.app_context():
            db.session.get(WorkflowRun, 1).backups = stored
            db.session.commit()
        codes = {
            u: web.get(u).status_code for u in ("/", "/runs", "/runs/1", "/projects/1")
        }
        check(f"pages work with {stored}", set(codes.values()) == {200}, codes)

    print("\nClient...\n")

    def registered(status: str, log: str, **cfg) -> dict | None:
        """The payload the client sends, or None if it skips the run."""
        path = tmp / "snakemake.log"
        path.write_text(LOGS[log])
        config = {"ngs_tracker": {"enabled": True, **(cfg or {"project_id": 1})}}
        with mock.patch.object(ngs, "_requests") as requests:
            for name in ("ConnectionError", "Timeout", "HTTPError"):
                setattr(requests.exceptions, name, type(name, (Exception,), {}))
            requests.post.return_value.json.return_value = {"id": 1}
            ngs.register_run(config, status=status, log_file=str(path))
            call = requests.patch.call_args or requests.post.call_args
        return call.kwargs["json"] if call else None

    check("completed run is registered", registered("completed", "finished"))
    sent = registered("failed", "first job failed")
    check("failed first job is registered", sent and sent["status"] == "failed", sent)
    check(
        "completed run without jobs is skipped",
        not registered("completed", "first job failed"),
    )
    for status in ("completed", "failed"):
        check(f"dry-run is skipped ({status})", not registered(status, "dry-run"))
    sent = registered("failed", "first job failed", run_id=1)
    check(
        "existing run gets its runtime",
        update(**(sent or {})).json.get("runtime_seconds") == 120,
        sent,
    )

    print()
    if failed:
        print(f"FAILED: {len(failed)} check(s):")
        for label in failed:
            print(f"  {label}")
        return 1
    print("All API and client checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
