"""
Checks for input that used to crash a page or stop the app from starting.
Run directly: python tests/page_errors_test.py

Uses a temporary home directory, database and storage directory, and no network.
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
    tmp = Path(tempfile.mkdtemp(prefix="ngs-tracker-page-errors-test-"))
    os.environ["HOME"] = os.environ["USERPROFILE"] = str(tmp)
    for var in (
        "NGS_DB_PATH",
        "NGS_STORAGE_PATH",
        "NGS_SNAPSHOT_DIR",
        "NGS_PASSWORD",
        "NGS_SETTINGS_DIR",
    ):
        os.environ.pop(var, None)
    settings_file = tmp / ".ngs-tracker" / "settings.json"
    settings_file.parent.mkdir()
    settings = {
        "db_path": str(tmp / "test.db"),
        "storage_path": str(tmp / "store"),
        "default_tags": ["pilot", "old"],
    }
    settings_file.write_text(json.dumps(settings))

    sys.path.insert(0, str(REPO))
    from app import app
    from config import get_default_tags, sync_from_db
    from models import (
        AttachedFile,
        Project,
        ResearchGroup,
        Researcher,
        WorkflowRun,
        db,
    )

    # Errors become 500 responses, as they do for a user
    app.config["PROPAGATE_EXCEPTIONS"] = False
    client = app.test_client()

    with app.app_context():
        group = ResearchGroup(name="First")
        project = Project(name="P", researcher=Researcher(name="R", group=group))
        db.session.add_all(
            [
                WorkflowRun(project=project, workflow_name="wf", tags="from-run"),
                ResearchGroup(name="Second"),
                ResearchGroup(name="Binned", trashed=True),
            ]
        )
        db.session.commit()

    print("\nDefault tags at startup...\n")
    with app.app_context():
        try:
            sync_from_db()
            error = ""
        except Exception as exc:
            error = repr(exc)
        check("a list in the old format does not stop the start", not error, error)
        names = {t["name"] for t in get_default_tags()}
        check("old and new tags are kept", names == {"pilot", "old", "from-run"}, names)

        del settings["default_tags"]
        settings_file.write_text(json.dumps(settings))
        sync_from_db()
        names = {t["name"] for t in get_default_tags()}
        check(
            "a new computer gets the built-in tags too",
            {"from-run", "failed-QC", "pilot"} <= names,
            names,
        )

    print("\nRenaming a group...\n")

    def rename(name):
        return client.post(
            "/groups/1/edit", data={"name": name, "description": "typed text"}
        )

    def group_name():
        with app.app_context():
            return db.session.get(ResearchGroup, 1).name

    resp = rename("Second")
    page = resp.get_data(as_text=True)
    check("an existing name is refused", resp.status_code == 200, resp.status_code)
    check("with a message", "already exists" in page)
    check("the typed description is kept", "typed text" in page)
    check("and the typed name", 'value="Second"' in page)
    resp = rename("Binned")
    check(
        "the message says if the other group is in the trash",
        "is in the trash" in resp.get_data(as_text=True),
        resp.status_code,
    )
    check("the typed name is kept here too", b'value="Binned"' in resp.data)
    check("the group keeps its name", group_name() == "First", group_name())
    check("saving without a new name works", rename("First").status_code == 302)
    check("a free name works", rename("Third").status_code == 302)
    check("and is saved", group_name() == "Third", group_name())

    print("\nJournal of a publication link...\n")
    # The lookup asks CrossRef: answer here instead, and note what is asked
    asked = []

    def lookup(url):
        asked.append(url)
        return "Test Journal"

    links = {
        "https://doi.org/10.1038/abc": True,
        "https://DOI.org/10.1038/abc": True,
        "HTTPS://DX.DOI.ORG/10.1038/abc": True,
        "doi.org/10.1038/abc": True,
        "//doi.org/10.1038/abc": True,
        "https://example.com/doi.org/10.1038/abc": False,
        "https://notdoi.org/10.1038/abc": False,
        "https://doi.org/": False,
        "https://www.nature.com/articles/abc": False,
        "http://[broken": False,
    }
    if "publications" in sys.modules:
        sys.modules["publications"].get_journal_name = lookup
    else:
        import requests

        def no_network(*args, **kwargs):
            raise requests.ConnectionError("no network in tests")

        requests.get = no_network
    for url, is_doi in links.items():
        with app.app_context():
            project = db.session.get(Project, 1)
            project.published = True
            project.publication_url = url
            db.session.commit()
        asked.clear()
        codes = [
            client.get(u).status_code for u in ("/stats", "/runs?journal=Test+Journal")
        ]
        check(f"pages work with {url}", codes == [200, 200], codes)
        expected = ["https://doi.org/10.1038/abc"] * 2 if is_doi else []
        check(f"{'' if is_doi else 'not '}looked up: {url}", asked == expected, asked)

    print("\nChanging the type of a file...\n")

    def upload(name, content, file_type):
        client.post(
            "/runs/1/upload",
            data={"file_type": file_type, "file": (io.BytesIO(content), name)},
        )
        with app.app_context():
            return AttachedFile.query.order_by(AttachedFile.id.desc()).first().id

    def change(file_id, file_type):
        return client.post(
            f"/files/{file_id}/edit",
            data={"original_filename": "f", "file_type": file_type},
            follow_redirects=True,
        )

    def parsed(file_id):
        with app.app_context():
            return db.session.get(AttachedFile, file_id).config_dict

    def pages():
        urls = ("/runs/1", "/runs", "/runs/1/report")
        return [client.get(u).status_code for u in urls]

    config = upload("config.yaml", b"genome: hg38\n", "config")
    resp = change(config, "mapping_rates")
    check("config to mapping rates: pages work", pages() == [200] * 3, pages())
    check("a message says that it has no rates", b"could not be read as" in resp.data)
    change(config, "mageck_results")
    check("config to MAGeCK results: pages work", pages() == [200] * 3, pages())
    change(config, "config")
    check("back to config: read again", parsed(config) == {"genome": "hg38"})
    change(config, "nonsense")
    check("an unknown type is refused", parsed(config) == {"genome": "hg38"})

    rates = upload("rates.csv", b"sample,mapping_rate\nA,87.5\n", "other")
    change(rates, "mapping_rates")
    data = parsed(rates) or {}
    check("other to mapping rates: read", data.get("rates") == [87.5], data)

    change(rates, "config")
    stale = json.dumps(data)
    for value in (b"NaN", b"inf"):
        bad = upload("bad.csv", b"sample,mapping_rate\nA," + value + b"\n", "other")
        resp = change(bad, "mapping_rates")
        check(
            f"a rate of {value.decode()} is refused with a message",
            parsed(bad) is None and b"could not be read as" in resp.data,
            parsed(bad),
        )

    genes = b"id\tneg|score\tneg|p-value\tneg|fdr\tpos|score\tpos|p-value\tpos|fdr\n"
    genes += b"TP53\t0.9\t0.9\t0.9\t0.001\t0.001\t0.01\n"
    mageck = upload("A.gene_summary.txt", genes, "results")
    change(mageck, "mageck_results")
    hits = [h["gene"] for h in (parsed(mageck) or {}).get("enriched", [])]
    check("results to MAGeCK results: read", hits == ["TP53"], hits)
    change(mageck, "mageck_results")
    check("the same type again: data is kept", parsed(mageck) is not None)

    # Left behind by the versions that did not read the file again
    with app.app_context():
        stale_mageck = db.session.get(AttachedFile, mageck).parsed_config
        no_gene = '{"enriched": [{"gene": null}], "depleted": []}'
        config_data = '{"genome": "hg38"}'
        old_ids = {}
        for label, file_type, content in (
            ("config data as mapping rates", "mapping_rates", config_data),
            ("config data as MAGeCK results", "mageck_results", config_data),
            ("a hit without a gene", "mageck_results", no_gene),
            ("mapping rates as config", "config", stale),
            ("MAGeCK results as config", "config", stale_mageck),
            ("config data as other", "other", config_data),
        ):
            old = AttachedFile(
                workflow_run_id=1,
                original_filename="old",
                stored_path="none",
                file_type=file_type,
                parsed_config=content,
            )
            db.session.add(old)
            db.session.flush()
            old_ids[label] = old.id
        # A second run, whose page looks for overlapping hits in the first
        db.session.add(WorkflowRun(project_id=1, workflow_name="wf2"))
        db.session.commit()
    for label, old_id in old_ids.items():
        check(f"ignored: {label}", parsed(old_id) is None, parsed(old_id))
    check("data of another type: pages work", pages() == [200] * 3, pages())
    upload_other = client.post(
        "/runs/2/upload",
        data={
            "file_type": "mageck_results",
            "file": (io.BytesIO(genes), "B.gene_summary.txt"),
        },
    )
    code = client.get("/runs/2").status_code
    check("also for another run", (upload_other.status_code, code) == (302, 200), code)

    print("\nPDF report with long texts...\n")
    from pypdf import PdfReader

    words = " ".join(f"word{i}" for i in range(6000))
    with app.app_context():
        run = db.session.get(WorkflowRun, 1)
        run.description = words
        run.backups = json.dumps([{"location": "Local", "path": "/x" * 9000}])
        run.shared_storage_path = "long path " * 800
        db.session.commit()
    resp = client.get("/runs/1/report")
    check("the report is made", resp.status_code == 200, resp.status_code)
    if resp.status_code == 200:
        text = " ".join(
            page.extract_text() for page in PdfReader(io.BytesIO(resp.data)).pages
        )
        missing = set(words.split()) - set(text.split())
        check("with the whole description", not missing, len(missing))

    print()
    if failed:
        print(f"{len(failed)} check(s) failed: {failed}")
        return 1
    print("All checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
