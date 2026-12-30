"""
Tests for the generic samples.csv parser and the POST /api/runs/<id>/samples
endpoint. Run directly: python tests/samples_test.py

Uses a temporary demo DB and storage dir (see smoke_test.py) — never touches
ngs_tracker.db or ~/.ngs-tracker/settings.json.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).parent.parent

failed = []


def check(label: str, condition: bool, detail: str = "") -> None:
    ok = bool(condition)
    print(
        f"  {'OK  ' if ok else 'FAIL'}  {label}"
        + (f"  ({detail})" if detail and not ok else "")
    )
    if not ok:
        failed.append(label)


def write(tmp: Path, name: str, text: str) -> Path:
    p = tmp / name
    p.write_text(text, encoding="utf-8")
    return p


def by_name(candidates):
    return {c["name"]: c["description"] for c in candidates}


def test_parser(tmp: Path) -> None:
    from helpers import extract_samples_from_sample_info

    print("\nParser checks (extract_samples_from_sample_info)...\n")

    # atac-seq / rna-seq-star-rmats: sample,condition,reference
    p = write(
        tmp,
        "atac.csv",
        "sample,condition,reference\n" "siCtrl_1,DMSO,no\n" "siKD_1,drugA,yes\n",
    )
    r = extract_samples_from_sample_info("atac-seq", p)
    d = by_name(r or [])
    check("atac-seq: condition only", d.get("siCtrl_1") == "DMSO", d.get("siCtrl_1"))
    check(
        "atac-seq: reference suffix",
        d.get("siKD_1") == "drugA (reference)",
        d.get("siKD_1"),
    )

    # chip-seq: sample,factor,control,genotype,treatment
    p = write(
        tmp,
        "chip.csv",
        "sample,factor,control,genotype,treatment\n"
        "H3K27ac_1,H3K27ac,input_1,WT,DMSO\n"
        "input_1,,,WT,DMSO\n",
    )
    r = extract_samples_from_sample_info("chip-seq", p)
    d = by_name(r or [])
    check(
        "chip-seq: genotype+treatment+factor+control",
        d.get("H3K27ac_1") == "WT DMSO H3K27ac (control: input_1)",
        d.get("H3K27ac_1"),
    )
    check(
        "chip-seq: control row has no control suffix",
        d.get("input_1") == "WT DMSO",
        d.get("input_1"),
    )

    # cut_and_run: sample,genotype,treatment,factor, (trailing comma -> empty header)
    p = write(
        tmp,
        "cutrun.csv",
        "sample,genotype,treatment,factor,\n" "H3K4me3_1,WT,DMSO,H3K4me3,\n",
    )
    r = extract_samples_from_sample_info("cut_and_run", p)
    d = by_name(r or [])
    check(
        "cut_and_run: trailing comma handled",
        d.get("H3K4me3_1") == "WT DMSO H3K4me3",
        d.get("H3K4me3_1"),
    )

    # damid-seq: quoted headers, "none" treatment skipped
    p = write(
        tmp,
        "damid.csv",
        '"sample","genotype","treatment"\n' '"Dam_1","WT","none"\n',
    )
    r = extract_samples_from_sample_info("damid-seq", p)
    d = by_name(r or [])
    check(
        "damid-seq: quoted headers parsed, 'none' skipped",
        d.get("Dam_1") == "WT",
        d.get("Dam_1"),
    )

    # eCLIP: sample,control,adapter (adapter ignored)
    p = write(
        tmp,
        "eclip.csv",
        "sample,control,adapter\n" "RBP_1,input_1,AGATCGGAAGAGC\n",
    )
    r = extract_samples_from_sample_info("eCLIP", p)
    d = by_name(r or [])
    check(
        "eCLIP: control only, adapter ignored",
        d.get("RBP_1") == "(control: input_1)",
        d.get("RBP_1"),
    )

    # long-read_TE: sample,condition,url (url ignored)
    p = write(
        tmp,
        "lrte.csv",
        "sample,condition,url\n" "sample1,timepoint0,http://example/foo\n",
    )
    r = extract_samples_from_sample_info("long-read_TE", p)
    d = by_name(r or [])
    check(
        "long-read_TE: url ignored", d.get("sample1") == "timepoint0", d.get("sample1")
    )

    # methyl-seq: sample,condition
    p = write(tmp, "methyl.csv", "sample,condition\n" "sample1,young\n")
    r = extract_samples_from_sample_info("methyl-seq", p)
    d = by_name(r or [])
    check("methyl-seq: condition", d.get("sample1") == "young", d.get("sample1"))

    # rip-seq: sample,treatment,genotype,control
    p = write(
        tmp, "rip.csv", "sample,treatment,genotype,control\n" "RBP1,DMSO,WT,IgG\n"
    )
    r = extract_samples_from_sample_info("rip-seq", p)
    d = by_name(r or [])
    check(
        "rip-seq: genotype before treatment, control suffix",
        d.get("RBP1") == "WT DMSO (control: IgG)",
        d.get("RBP1"),
    )

    # rna-seq-salmon-deseq2 / star-deseq2 / tt-seq: sample,genotype,treatment,reference
    p = write(
        tmp,
        "salmon.csv",
        "sample,genotype,treatment,reference\n"
        "WT_1,WT,DMSO,yes\n"
        "KO_1,KO,DMSO,no\n",
    )
    r = extract_samples_from_sample_info("rna-seq-salmon-deseq2", p)
    d = by_name(r or [])
    check(
        "salmon-deseq2: reference row",
        d.get("WT_1") == "WT DMSO (reference)",
        d.get("WT_1"),
    )
    check(
        "salmon-deseq2: non-reference row (sheet without batch)",
        d.get("KO_1") == "KO DMSO",
        d.get("KO_1"),
    )

    # rna-seq-star-tetranscripts: with batch, >1 distinct value -> suffix shown
    p = write(
        tmp,
        "tetx_batch.csv",
        "sample,genotype,treatment,reference,batch\n"
        "WT_1,WT,DMSO,no,1\n"
        "KO_1,KO,DMSO,no,2\n",
    )
    r = extract_samples_from_sample_info("rna-seq-star-tetranscripts", p)
    d = by_name(r or [])
    check(
        "tetranscripts: batch suffix (2 distinct batches)",
        d.get("WT_1") == "WT DMSO (batch 1)",
        d.get("WT_1"),
    )
    check(
        "tetranscripts: batch suffix row 2",
        d.get("KO_1") == "KO DMSO (batch 2)",
        d.get("KO_1"),
    )

    # Single distinct batch value -> no suffix
    p = write(
        tmp,
        "tetx_onebatch.csv",
        "sample,genotype,treatment,reference,batch\n"
        "WT_1,WT,DMSO,no,1\n"
        "WT_2,WT,DMSO,no,1\n",
    )
    r = extract_samples_from_sample_info("rna-seq-star-tetranscripts", p)
    d = by_name(r or [])
    check(
        "tetranscripts: single batch value -> no suffix",
        d.get("WT_1") == "WT DMSO",
        d.get("WT_1"),
    )

    # TSV variant
    p = write(tmp, "atac.tsv", "sample\tcondition\treference\n" "siCtrl_1\tDMSO\tno\n")
    r = extract_samples_from_sample_info("atac-seq", p)
    d = by_name(r or [])
    check("TSV parsed", d.get("siCtrl_1") == "DMSO", d.get("siCtrl_1"))

    # None / NA treatment variants
    p = write(
        tmp,
        "none_variants.csv",
        "sample,genotype,treatment\n" "s1,WT,None\n" "s2,WT,NA\n" "s3,WT,none\n",
    )
    r = extract_samples_from_sample_info("atac-seq", p)
    d = by_name(r or [])
    check("None variant skipped", d.get("s1") == "WT", d.get("s1"))
    check("NA variant skipped", d.get("s2") == "WT", d.get("s2"))
    check("none variant skipped", d.get("s3") == "WT", d.get("s3"))

    # Blank rows and duplicate names
    p = write(
        tmp,
        "dupes.csv",
        "sample,condition\n" "s1,DMSO\n" "\n" "s1,drugA\n" ",foo\n" "s2,DMSO\n",
    )
    r = extract_samples_from_sample_info("atac-seq", p)
    names = [c["name"] for c in (r or [])]
    check(
        "blank rows skipped, duplicates dropped, order kept",
        names == ["s1", "s2"],
        names,
    )
    check("first occurrence wins for duplicate", by_name(r).get("s1") == "DMSO")

    # No 'sample' column -> None
    p = write(tmp, "no_sample.csv", "name,condition\n" "s1,DMSO\n")
    r = extract_samples_from_sample_info("atac-seq", p)
    check("no sample column -> None", r is None)

    # crispr-screens stats.csv still works
    p = write(
        tmp,
        "stats.csv",
        "test,control\n" "sg1;sg2,ctrl1\n" "ctrl1,ctrl2\n",
    )
    r = extract_samples_from_sample_info("crispr-screens", p)
    d = by_name(r or [])
    check("crispr-screens: test-only role", d.get("sg1") == "test", d.get("sg1"))
    check(
        "crispr-screens: dual role (test+control)",
        d.get("ctrl1") == "control/test",
        d.get("ctrl1"),
    )
    check(
        "crispr-screens: control-only role", d.get("ctrl2") == "control", d.get("ctrl2")
    )


def test_api(tmp: Path) -> None:
    demo_db = tmp / "demo.db"
    demo_files = tmp / "storage"
    demo_files.mkdir()

    os.environ["NGS_DB_PATH"] = str(demo_db)
    os.environ["NGS_STORAGE_PATH"] = str(demo_files)

    print("\nCreating demo database for API checks...")
    result = subprocess.run(
        [sys.executable, str(REPO / "create_demo_db.py"), "--out", str(demo_db)],
        cwd=str(REPO),
    )
    if result.returncode != 0:
        check("create_demo_db.py", False)
        return

    sys.path.insert(0, str(REPO))
    import app as flask_app
    from config import get_api_key

    client = flask_app.app.test_client()
    headers = {"X-Api-Key": get_api_key()}

    print("\nAPI checks (POST /api/runs/<id>/samples)...\n")

    # Create a run to work with
    resp = client.post(
        "/api/runs",
        data=json.dumps(
            {"project_id": 1, "workflow_name": "atac-seq", "status": "completed"}
        ),
        content_type="application/json",
        headers=headers,
    )
    run_id = resp.get_json()["id"]
    check("run created", resp.status_code == 201)

    # 400 — no sample_info attachment yet
    resp = client.post(
        f"/api/runs/{run_id}/samples", content_type="application/json", headers=headers
    )
    check(
        "400 when no sample_info attachment", resp.status_code == 400, resp.get_json()
    )

    # Attach a sample_info file
    sample_info = write(
        tmp,
        "samples.csv",
        "sample,genotype,treatment,reference\n"
        "siCtrl_1,siCtrl,DMSO,yes\n"
        "siKD_1,siKD,DMSO,no\n",
    )
    resp = client.post(
        f"/api/runs/{run_id}/files",
        data=json.dumps({"file_path": str(sample_info), "file_type": "sample_info"}),
        content_type="application/json",
        headers=headers,
    )
    check("sample_info attached", resp.status_code == 201)

    # Link from attachment
    resp = client.post(
        f"/api/runs/{run_id}/samples", content_type="application/json", headers=headers
    )
    body = resp.get_json()
    check("link from attachment: 201", resp.status_code == 201, body)
    check(
        "link from attachment: linked=2, created=2",
        body.get("linked") == 2 and body.get("created") == 2,
        body,
    )
    check(
        "link from attachment: sample names",
        set(body.get("samples", [])) == {"siCtrl_1", "siKD_1"},
        body,
    )

    # Re-link: same names should not duplicate Sample records, links replaced
    resp = client.post(
        f"/api/runs/{run_id}/samples", content_type="application/json", headers=headers
    )
    body2 = resp.get_json()
    check("re-link: 201", resp.status_code == 201)
    check(
        "re-link: linked=2, created=0 (reused)",
        body2.get("linked") == 2 and body2.get("created") == 0,
        body2,
    )

    resp = client.get(f"/api/runs/{run_id}", headers=headers)

    # Explicit samples body with prefix — different project to avoid name clash
    resp = client.post(
        "/api/runs",
        data=json.dumps(
            {"project_id": 1, "workflow_name": "atac-seq", "status": "completed"}
        ),
        content_type="application/json",
        headers=headers,
    )
    run_id2 = resp.get_json()["id"]
    resp = client.post(
        f"/api/runs/{run_id2}/samples",
        data=json.dumps(
            {
                "prefix": "GSE1_",
                "samples": [
                    {"name": "siCtrl_1", "description": "siCtrl"},
                    {"name": "siKD_1", "description": "siKD"},
                ],
            }
        ),
        content_type="application/json",
        headers=headers,
    )
    body3 = resp.get_json()
    check("explicit samples + prefix: 201", resp.status_code == 201, body3)
    check(
        "explicit samples + prefix: names prefixed, created=2 (no clash with run 1's samples)",
        set(body3.get("samples", [])) == {"GSE1_siCtrl_1", "GSE1_siKD_1"}
        and body3.get("created") == 2,
        body3,
    )

    # Malformed samples body -> 400
    resp = client.post(
        f"/api/runs/{run_id2}/samples",
        data=json.dumps({"samples": "not-a-list"}),
        content_type="application/json",
        headers=headers,
    )
    check("malformed samples body -> 400", resp.status_code == 400, resp.get_json())

    # Non-object body (a JSON array) -> 400, not a 500
    resp = client.post(
        f"/api/runs/{run_id2}/samples",
        data=json.dumps([{"name": "s1"}]),
        content_type="application/json",
        headers=headers,
    )
    check("JSON array body -> 400", resp.status_code == 400, resp.get_json())

    # Unparseable (truncated) JSON body -> 400, not silently {}
    resp = client.post(
        f"/api/runs/{run_id2}/samples",
        data='{"samples":[',
        content_type="application/json",
        headers=headers,
    )
    check("truncated JSON body -> 400", resp.status_code == 400, resp.get_json())

    # Null name in explicit samples -> skipped, not turned into the string "None"
    resp = client.post(
        f"/api/runs/{run_id2}/samples",
        data=json.dumps({"samples": [{"name": None}, {"name": "s_ok"}]}),
        content_type="application/json",
        headers=headers,
    )
    body4 = resp.get_json()
    check(
        "null name skipped, valid name still linked",
        resp.status_code == 201 and body4.get("samples") == ["s_ok"],
        body4,
    )

    # Duplicate name in explicit samples -> linked once, not twice
    resp = client.post(
        f"/api/runs/{run_id2}/samples",
        data=json.dumps(
            {"samples": [{"name": "dup_1"}, {"name": "dup_1", "description": "second"}]}
        ),
        content_type="application/json",
        headers=headers,
    )
    body5 = resp.get_json()
    check(
        "duplicate explicit name linked once",
        body5.get("linked") == 1 and body5.get("samples") == ["dup_1"],
        body5,
    )

    # 404 — unknown run
    resp = client.post(
        "/api/runs/999999/samples", content_type="application/json", headers=headers
    )
    check("404 for unknown run", resp.status_code == 404, resp.status_code)

    # Newest sample_info attachment is preferred over a stale older one
    resp = client.post(
        "/api/runs",
        data=json.dumps(
            {"project_id": 1, "workflow_name": "atac-seq", "status": "completed"}
        ),
        content_type="application/json",
        headers=headers,
    )
    run_id3 = resp.get_json()["id"]

    old_info = write(tmp, "old_samples.csv", "sample,condition\nold_1,DMSO\n")
    client.post(
        f"/api/runs/{run_id3}/files",
        data=json.dumps({"file_path": str(old_info), "file_type": "sample_info"}),
        content_type="application/json",
        headers=headers,
    )
    new_info = write(tmp, "new_samples.csv", "sample,condition\nnew_1,DMSO\n")
    client.post(
        f"/api/runs/{run_id3}/files",
        data=json.dumps({"file_path": str(new_info), "file_type": "sample_info"}),
        content_type="application/json",
        headers=headers,
    )
    resp = client.post(
        f"/api/runs/{run_id3}/samples", content_type="application/json", headers=headers
    )
    body6 = resp.get_json()
    check(
        "newest sample_info attachment wins over an older one",
        body6.get("samples") == ["new_1"],
        body6,
    )


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ngs-tracker-samples-test-"))
    sys.path.insert(0, str(REPO))
    # Before config.py is imported, which reads it at import time
    os.environ["NGS_SETTINGS_DIR"] = str(tmp / "settings")

    test_parser(tmp)
    test_api(tmp)

    print()
    if failed:
        print(f"FAILED: {len(failed)} check(s):")
        for f in failed:
            print(f"  {f}")
        return 1
    print("All samples checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
