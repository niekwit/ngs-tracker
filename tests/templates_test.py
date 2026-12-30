"""
Checks that names and notes cannot break or take over a page.
Run directly: python tests/templates_test.py

Uses a temporary home directory, database and storage directory — never touches
ngs_tracker.db or ~/.ngs-tracker.
"""

import json
import os
import re
import sys
import tempfile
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


def unsafe_handlers(template: str) -> list[str]:
    """Event handlers in a template that have a value inserted into them."""
    return re.findall(
        r"""\son\w+\s*=\s*(?:"[^"]*\{\{|'[^']*\{\{)|\bconfirm\(\s*["'`][^\n]*\{\{""",
        template,
        re.IGNORECASE,
    )


class Confirmations(HTMLParser):
    """Collects the confirmation message of every form, as a browser reads it."""

    def __init__(self):
        super().__init__()
        self.messages: list[tuple[str, str]] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and "data-confirm" in a:
            self.messages.append((a.get("action", ""), a["data-confirm"]))


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ngs-tracker-templates-test-"))
    os.environ["HOME"] = os.environ["USERPROFILE"] = str(tmp)
    for var in ("NGS_DB_PATH", "NGS_STORAGE_PATH", "NGS_SNAPSHOT_DIR", "NGS_PASSWORD"):
        os.environ.pop(var, None)
    os.environ.pop("NGS_SETTINGS_DIR", None)
    name = """O'Brien "x" <b>"""
    settings_file = tmp / ".ngs-tracker" / "settings.json"
    settings_file.parent.mkdir()
    settings_file.write_text(
        json.dumps(
            {
                "db_path": str(tmp / "test.db"),
                "storage_path": str(tmp / "store"),
                "users": [name],
            }
        )
    )

    print("\nTemplates...\n")
    for path in sorted((REPO / "templates").rglob("*.html")):
        text = path.read_text(encoding="utf-8")
        handlers = unsafe_handlers(text)
        if handlers:
            check(f"{path.name}: no values in event handlers", False, handlers)
    for example in (
        """<form onsubmit="return confirm('Delete {{ x }}?')">""",
        """<form onsubmit = 'return confirm("Delete {{ x }}?")'>""",
        """<form onsubmit="return confirm('Delete "{{ x }}"?')">""",
        """<a ONCLICK="go({{ x }})">""",
    ):
        check(f"found: {example}", unsafe_handlers(example))
    check(
        "not found: data-confirm", not unsafe_handlers('<form data-confirm="{{ x }}">')
    )
    base = (REPO / "templates" / "base.html").read_text(encoding="utf-8")
    check(
        "Markdown is only shown after sanitising",
        re.findall(r"marked\.parse", base) == ["marked.parse"]
        and "DOMPurify.sanitize(marked.parse(text)" in base,
    )

    sys.path.insert(0, str(REPO))
    from app import app
    from models import (
        AttachedFile,
        Project,
        ProjectScript,
        ResearchGroup,
        Researcher,
        Sample,
        ScriptOutputFile,
        WorkflowRun,
        db,
    )

    client = app.test_client()
    with app.app_context():
        researcher = Researcher(name=name, group=ResearchGroup(name=name))
        project = Project(name=name, researcher=researcher)
        run = WorkflowRun(project=project, workflow_name="wf")
        file = dict(original_filename=name, stored_path="none")
        script = ProjectScript(project=project, language="R", **file)
        db.session.add_all(
            [
                run,
                Sample(project=project, name=name),
                AttachedFile(run=run, **file),
                ScriptOutputFile(script=script, **file),
            ]
        )
        db.session.commit()

    check(
        "confirmations work before the libraries are loaded",
        "data-confirm" in base.split("</head>")[0],
    )

    print("\nConfirmations with quotes in the name...\n")
    for url, action in {
        "/groups": "/groups/1/delete",
        "/projects/1": "/samples/1/delete",
        "/samples/1": "/samples/1/delete",
        "/runs/1": "/files/1/delete",
        "/scripts/1": "/script-outputs/1/delete",
        "/setup": "",
    }.items():
        parser = Confirmations()
        parser.feed(client.get(url).get_data(as_text=True))
        found = [m for a, m in parser.messages if a == action or not action]
        check(f"{url} asks with the full name", any(name in m for m in found), found)
    parser = Confirmations()
    parser.feed(client.get("/projects/1").get_data(as_text=True))
    message = dict(parser.messages).get("/scripts/1/delete", "")
    check("/projects/1 asks for scripts too", name in message, message)

    print("\nDuplicate warning...\n")
    evil = "<img src=x onerror=alert(1)>"
    data = {"project_id": 1, "workflow_name": evil, "run_date": "2026-01-02"}
    client.post("/runs/new", data=data)
    page = client.post("/runs/new", data=data, follow_redirects=True).get_data(
        as_text=True
    )
    check("warning is shown with its link", re.search(r'<a href="/runs/2"', page))
    check("workflow name is escaped", "Possible duplicate" in page and evil not in page)

    print()
    if failed:
        print(f"FAILED: {len(failed)} check(s):")
        for label in failed:
            print(f"  {label}")
        return 1
    print("All template checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
