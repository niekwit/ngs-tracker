# REST API

NGS Tracker exposes a JSON REST API at `/api/`. Use it to create and update workflow runs from pipeline scripts, CI jobs, or any automation tool.

## Authentication

Every endpoint except `/api/health` requires an API key.

Pass the key in one of two ways:

```
X-Api-Key: <your-key>
```

or as a query parameter:

```
GET /api/runs?api_key=<your-key>
```

### Getting your API key

Your API key is shown on the **Settings** page (gear icon in the navbar), in the **REST API Key** section. Click the copy button to copy it to the clipboard. The key is hidden when you connect from another computer and no password is set (see [Access from other computers](installation.md#access-from-other-computers)).

### Rotating the key

Click **Rotate key** on the Settings page. All scripts using the old key will need updating — the old key stops working immediately.

The key is a 256-bit URL-safe random string generated with Python's `secrets.token_urlsafe(32)` and stored in `~/.ngs-tracker/settings.json`.

---

## Base URL

```
http://127.0.0.1:5000/api
```

Change host/port via `NGS_HOST` and `NGS_PORT` environment variables (see [Installation](installation.md)).

---

## Endpoints at a glance

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/api/health` | No | Liveness check |
| `GET` | `/api/runs` | Yes | List workflow runs |
| `GET` | `/api/runs/<id>` | Yes | Get a single run |
| `POST` | `/api/runs` | Yes | Create a new run |
| `PATCH` | `/api/runs/<id>` | Yes | Update a run |
| `POST` | `/api/runs/<id>/files` | Yes | Attach a file from disk to a run |
| `POST` | `/api/runs/<id>/samples` | Yes | Link samples to a run |
| `GET` | `/api/projects` | Yes | List projects |
| `GET` | `/api/researchers` | Yes | List researchers |

---

## Error responses

Errors return JSON with an `error` key:

```json
{"error": "Unauthorized — provide a valid X-Api-Key header"}
```

| HTTP status | Meaning |
|-------------|---------|
| `400` | Bad request — missing required field or invalid value |
| `401` | Missing or incorrect API key |
| `404` | Record not found |

There is one exception: if the run ID or the path in the URL does not exist, the `404` response is an HTML page. Check the status code before parsing the body as JSON.

---

## `GET /api/health`

No authentication required. Use this to check that the server is reachable.

**Response**

```json
{"status": "ok"}
```

**curl**

```bash
curl http://127.0.0.1:5000/api/health
```

---

## `GET /api/runs`

List all workflow runs, newest first.

**Query parameters**

| Parameter | Type | Description |
|-----------|------|-------------|
| `status` | string | Filter by status: `completed`, `running`, `pending`, `failed` |
| `project_id` | integer | Filter by project ID |
| `researcher_id` | integer | Filter by researcher ID |
| `date_from` | string | Include only runs on or after this date (`YYYY-MM-DD`) |
| `date_to` | string | Include only runs on or before this date (`YYYY-MM-DD`) |

**Response** — array of [run objects](#run-object)

**curl**

```bash
# All runs
curl -H "X-Api-Key: $KEY" http://127.0.0.1:5000/api/runs

# Only failed runs
curl -H "X-Api-Key: $KEY" "http://127.0.0.1:5000/api/runs?status=failed"

# Runs for project 3
curl -H "X-Api-Key: $KEY" "http://127.0.0.1:5000/api/runs?project_id=3"

# Runs in a date range
curl -H "X-Api-Key: $KEY" "http://127.0.0.1:5000/api/runs?date_from=2025-01-01&date_to=2025-06-30"
```

**Python**

```python
import requests

KEY = "your-api-key"
BASE = "http://127.0.0.1:5000/api"
headers = {"X-Api-Key": KEY}

runs = requests.get(f"{BASE}/runs", headers=headers).json()
failed = [r for r in runs if r["status"] == "failed"]
```

---

## `GET /api/runs/<id>`

Get a single workflow run by its integer ID.

**Response** — a single [run object](#run-object)

**curl**

```bash
curl -H "X-Api-Key: $KEY" http://127.0.0.1:5000/api/runs/42
```

---

## `POST /api/runs`

Create a new workflow run.

**Request body** — JSON

| Field | Type | Required | Default | Description |
|-------|------|----------|---------|-------------|
| `project_id` | integer | Yes* | — | ID of the project this run belongs to |
| `project` | string | Yes* | — | Project name (alternative to `project_id`) |
| `workflow_name` | string | No | `""` | Name of the workflow |
| `workflow_tag` | string | No | `""` | Release tag (e.g. `v2.1.0`) |
| `workflow_system` | string | No | `"snakemake"` | One of `snakemake`, `nextflow`, `cwl`, `other` |
| `status` | string | No | `"completed"` | One of `completed`, `running`, `pending`, `failed` |
| `description` | string | No | `""` | Short free-text summary |
| `notes` | string | No | `""` | Long-form Markdown notes |
| `tags` | array of strings | No | `[]` | Tag labels |
| `run_date` | string | No | now | ISO 8601 datetime (e.g. `2025-06-14T09:00:00`) |
| `created_by` | string | No | `""` | Name of the user creating the run |
| `backups` | array of objects | No | `[]` | Backup records (see below) |
| `runtime_seconds` | number | No | — | Total runtime in seconds |

*Provide either `project_id` or `project` (name string); `project_id` takes precedence.

**Backup object**

```json
{"location": "RCS", "path": "/rcs/scratch/jones/rna-seq-2025"}
```

`location` is required and `path` is optional. Use one of the backup location names configured in Settings: other names are accepted, but shown as `(removed)`.

**Response** — the created [run object](#run-object), HTTP `201`

If the run looks like a [duplicate](runs.md#duplicate-detection), it is still created, and the response has two more fields:

| Field | Type | Description |
|-------|------|-------------|
| `duplicate_warning` | boolean | Always `true`; the field is left out if there are no duplicates |
| `duplicate_of` | array of integers | IDs of the runs it may duplicate |

**curl**

```bash
curl -X POST http://127.0.0.1:5000/api/runs \
  -H "X-Api-Key: $KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "project": "RNA-seq timecourse",
    "workflow_name": "rna-seq-pipeline",
    "workflow_tag": "v2.1.0",
    "workflow_system": "snakemake",
    "status": "completed",
    "description": "6-timepoint timecourse, n=3",
    "tags": ["RNA-seq", "timecourse"],
    "run_date": "2025-06-14T09:00:00"
  }'
```

**Python**

```python
resp = requests.post(
    f"{BASE}/runs",
    headers=headers,
    json={
        "project_id": 3,
        "workflow_name": "chip-seq-pipeline",
        "workflow_tag": "v1.3.0",
        "workflow_system": "snakemake",
        "status": "completed",
        "tags": ["ChIP-seq", "H3K27ac"],
    },
)
run = resp.json()
print(f"Created run {run['id']}")
```

---

## `PATCH /api/runs/<id>`

Update an existing run. Only the fields you provide are changed.

**Request body** — JSON (all fields optional)

| Field | Type | Description |
|-------|------|-------------|
| `status` | string | New status: `completed`, `running`, `pending`, `failed` |
| `description` | string | Replaces the current description |
| `notes` | string | Replaces the current notes (Markdown) |
| `workflow_tag` | string | Replaces the current release tag |
| `tags` | array of strings or comma-string | Replaces current tags |
| `backups` | array of objects | Replaces current backup records. Each needs a `location`; `path` is optional |
| `runtime_seconds` | number or `null` | Replaces the current runtime; `null` clears it |

**Response** — the updated [run object](#run-object)

**curl**

```bash
# Mark a run as failed
curl -X PATCH http://127.0.0.1:5000/api/runs/42 \
  -H "X-Api-Key: $KEY" \
  -H "Content-Type: application/json" \
  -d '{"status": "failed", "notes": "Job crashed at step 3 — out of memory."}'

# Add a backup record
curl -X PATCH http://127.0.0.1:5000/api/runs/42 \
  -H "X-Api-Key: $KEY" \
  -H "Content-Type: application/json" \
  -d '{"backups": [{"location": "RCS", "path": "/rcs/scratch/jones/chip-2025"}]}'
```

**Python**

```python
requests.patch(
    f"{BASE}/runs/42",
    headers=headers,
    json={"status": "completed", "workflow_tag": "v2.1.1"},
)
```

---

## `POST /api/runs/<id>/files`

Attach a file that already exists on the server's filesystem to a workflow run. This is the recommended way to record output files from a Snakemake or Nextflow pipeline — the pipeline knows its output paths, so there is no need to re-upload them over HTTP.

The file is **copied** into NGS Tracker's storage directory. The original file is not moved or deleted.

**Request body** — JSON

| Field | Type | Required | Default | Description |
|-------|------|----------|---------|-------------|
| `file_path` | string | Yes | — | Absolute path to the file on disk |
| `file_type` | string | No | `"other"` | One of `config`, `sample_info`, `qc`, `results`, `mapping_rates`, `mageck_results`, `snakemake_log`, `other` |
| `description` | string | No | `""` | Short label shown in the UI |
| `cutoff_column` | string | No | `"fdr"` | `mageck_results` only: `score`, `p-value` or `fdr` — the gene summary column used to select hits |
| `cutoff_value` | number | No | `0.25` | `mageck_results` only: genes at or below this value are stored as hits |
| `comparison` | string | No | file name | `mageck_results` only: comparison label; defaults to the file name without `.gene_summary.txt` |

**Response** — a [file object](#file-object), HTTP `201`

If a `mageck_results` file cannot be parsed, it is still attached, but without hits. The response then has a `warning` field with a message.

**curl**

```bash
curl -X POST http://127.0.0.1:5000/api/runs/42/files \
  -H "X-Api-Key: $KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "file_path": "/home/user/projects/rna-seq/results/multiqc_report.html",
    "file_type": "qc",
    "description": "MultiQC report"
  }'
```

**Snakemake `onsuccess` example**

```python
# Snakefile
onsuccess:
    import requests

    base = "http://127.0.0.1:5000/api"
    key  = os.environ["NGS_TRACKER_KEY"]
    headers = {"X-Api-Key": key}

    # First create the run record
    run = requests.post(f"{base}/runs", headers=headers, json={
        "project_id": NGS_PROJECT_ID,
        "workflow_name": "rna-seq-pipeline",
        "workflow_tag": config["workflow_tag"],
        "status": "completed",
    }).json()
    run_id = run["id"]

    # Then attach output files
    output_files = [
        ("/path/to/results/multiqc_report.html", "qc",      "MultiQC report"),
        ("/path/to/results/counts.tsv",           "results", "DESeq2 count matrix"),
        ("/path/to/config/config.yaml",            "config",  "Pipeline config"),
    ]
    for path, ftype, desc in output_files:
        requests.post(f"{base}/runs/{run_id}/files", headers=headers, json={
            "file_path": path,
            "file_type": ftype,
            "description": desc,
        })
```

---

## `POST /api/runs/<id>/samples`

Link samples to a run — reusing or creating `Sample` records by name within the run's project — exactly as the **Samples from Sample Info** confirmation page does in the UI. Replaces the run's existing sample links.

By default, samples are extracted from the run's `sample_info` attachment (see [Sample Info files](runs.md#sample-info-files)). If the run has several `sample_info` files, the newest one that yields samples is used. You can instead pass an explicit list of samples in the request body.

**Request body** — JSON (all fields optional)

| Field | Type | Description |
|-------|------|-------------|
| `samples` | array of objects | Explicit samples instead of parsing the `sample_info` attachment — each `{"name": ..., "description": ...}` |
| `prefix` | string | Prepended to every sample name. Samples are matched by name **per project** — use this so data sets that reuse names (e.g. `siCtrl_3`) don't merge into one sample record |

**Response** — HTTP `201`

```json
{"run_id": 42, "linked": 6, "created": 2, "samples": ["siCtrl_1", "siCtrl_2", "siKD_1"]}
```

| Status | Meaning |
|--------|---------|
| `400` | No samples could be extracted — no `sample_info` attachment, an unsupported format, or an unparseable file; or `samples` was malformed |
| `404` | Run not found |

**curl**

```bash
# From the run's sample_info attachment
curl -X POST http://127.0.0.1:5000/api/runs/42/samples \
  -H "X-Api-Key: $KEY"

# From an explicit list, with a prefix to avoid name collisions
curl -X POST http://127.0.0.1:5000/api/runs/42/samples \
  -H "X-Api-Key: $KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "prefix": "GSE233957_",
    "samples": [
      {"name": "siCtrl_1", "description": "siCtrl"},
      {"name": "siKD_1", "description": "siKD"}
    ]
  }'
```

**Python**

```python
resp = requests.post(f"{BASE}/runs/42/samples", headers=headers, json={"prefix": "GSE233957_"})
print(resp.json())
```

---

## `GET /api/projects`

List all projects, ordered by group → researcher → project name.

**Response** — array of [project objects](#project-object)

**curl**

```bash
curl -H "X-Api-Key: $KEY" http://127.0.0.1:5000/api/projects
```

---

## `GET /api/researchers`

List all researchers, ordered by group → name.

**Response** — array of [researcher objects](#researcher-object)

**curl**

```bash
curl -H "X-Api-Key: $KEY" http://127.0.0.1:5000/api/researchers
```

---

## Response schemas

(file-object)=
### File object

Returned by `POST /api/runs/<id>/files`.

```json
{
  "id": 17,
  "workflow_run_id": 42,
  "original_filename": "multiqc_report.html",
  "file_type": "qc",
  "type_label": "QC",
  "description": "MultiQC report",
  "uploaded_at": "2025-06-14T09:15:00"
}
```

(run-object)=
### Run object

```json
{
  "id": 42,
  "project_id": 3,
  "project": "RNA-seq timecourse",
  "researcher": "Alice Johnson",
  "group": "Jones Lab",
  "workflow_name": "rna-seq-pipeline",
  "workflow_tag": "v2.1.0",
  "workflow_system": "snakemake",
  "description": "6-timepoint timecourse, n=3",
  "status": "completed",
  "run_date": "2025-06-14T09:00:00",
  "tags": ["RNA-seq", "timecourse"],
  "notes": "## Results\n\nAll samples passed QC.",
  "backups": [
    {"location": "RCS", "path": "/rcs/scratch/jones/rna-seq-2025"}
  ],
  "created_by": "alice",
  "runtime_seconds": 5400
}
```

(project-object)=
### Project object

```json
{
  "id": 3,
  "name": "RNA-seq timecourse",
  "description": "6-hour TNF-alpha timecourse in HeLa cells",
  "researcher_id": 1,
  "researcher": "Alice Johnson",
  "group": "Jones Lab",
  "published": false,
  "publication_url": ""
}
```

(researcher-object)=
### Researcher object

```json
{
  "id": 1,
  "name": "Alice Johnson",
  "email": "alice@example.ac.uk",
  "group_id": 1,
  "group": "Jones Lab"
}
```

---

## Pipeline integration

### Snakemake — using the `ngs_tracker` client (recommended)

NGS Tracker ships a lightweight Python client in the `ngs_tracker/` package.
Install it directly from GitHub into your workflow's conda environment — it only
requires `requests`, nothing from the web server stack:

```bash
pip install git+https://github.com/niekwit/ngs-tracker.git
```

To upgrade to the latest version:

```bash
pip install --upgrade git+https://github.com/niekwit/ngs-tracker.git
```

If the version number has not changed but you need to pick up a bug fix, use `--force-reinstall`:

```bash
pip install --force-reinstall git+https://github.com/niekwit/ngs-tracker.git
```

**Step 1 — add an `ngs_tracker` block to your workflow's `config.yaml`**

```yaml
ngs_tracker:
  enabled: true                           # set to false to skip registration

  # Connection
  base_url: "http://127.0.0.1:5000/api"  # change host/port if needed

  # Run identity  (find project_id on the project detail page)
  project_id: 3
  workflow_name: "rna-seq-pipeline"
  workflow_tag: "v2.1.0"
  workflow_system: "snakemake"            # snakemake | nextflow | cwl | other
  description: "Full timecourse run"
  tags:
    - RNA-seq
    - timecourse

  # Files to attach — paths relative to the working directory or absolute.
  # Glob wildcards (* ?) are supported and expand at registration time.
  # type: config | sample_info | qc | results | mapping_rates | mageck_results | snakemake_log | other
  files:
    - path: "config/config.yaml"
      type: config
      description: "Pipeline config"
    - path: "results/qc/multiqc_report.html"
      type: qc
      description: "MultiQC report"
    - path: "results/counts/all_counts.tsv"
      type: results
      description: "Count matrix"
    # Required for link_samples below — a samples.csv with a 'sample' column
    - path: "config/samples.csv"
      type: sample_info
      description: "Sample sheet"
    - path: "results/mapping_rates.csv"
      type: mapping_rates
      description: "STAR alignment mapping rates"
    - path: "results/mageck/*/*CNV-corrected/*.gene_summary.txt"
      type: mageck_results
      cutoff_column: fdr       # score | p-value | fdr
      cutoff_value: 0.25
    - path: "logs/snakemake/*.log"
      type: snakemake_log
      description: "Snakemake log"

  # Link samples parsed from the 'sample_info' file attached above, after
  # files are attached. true, or a dict with 'prefix' to prepend to every
  # linked sample name (avoids merging reused names like 'siCtrl_3' across
  # data sets within the same project).
  link_samples:
    prefix: "GSE233957_"
```

A fully commented template is included in the package at
`ngs_tracker/example_config.yaml`.

**File types**

| Type | Description |
|------|-------------|
| `config` | Workflow configuration file |
| `sample_info` | Sample sheet or metadata |
| `qc` | Quality-control reports (MultiQC, FastQC, etc.) |
| `results` | Result tables, count matrices, peak files |
| `mapping_rates` | CSV of `sample,mapping_rate` — parsed and displayed as a bar chart |
| `mageck_results` | MAGeCK (RRA) `gene_summary.txt` — hits at or below `cutoff_column` / `cutoff_value` are stored as enriched (`pos\|`) and depleted (`neg\|`) genes; see [MAGeCK results](runs.md#mageck-results) |
| `snakemake_log` | Snakemake main log — runtime is parsed automatically from this file |
| `other` | Anything else |

**Glob patterns**

File paths may contain `*` or `?` wildcards. They are expanded relative to the
working directory at registration time. This is useful for Snakemake logs whose
names include a timestamp:

```yaml
- path: "logs/snakemake/*.log"
  type: snakemake_log
  description: "Snakemake log"
```

**Step 2 — add `onsuccess` / `onerror` to your `Snakefile`**

```python
onsuccess:
    try:
        from ngs_tracker import register_run
        register_run(config, log_file=log)   # 'log' is Snakemake's built-in log path
    except ImportError:
        pass
    except Exception as exc:
        logger.warning(f"NGS Tracker registration skipped: {exc}")

onerror:
    try:
        from ngs_tracker import register_run
        register_run(config, status="failed", log_file=log)
    except ImportError:
        pass
    except Exception as exc:
        logger.warning(f"NGS Tracker failure registration skipped: {exc}")
```

:::{tip}
The two-clause `except` block keeps your workflow safe in all failure modes:

- `ImportError` — ngs-tracker is not installed (e.g. CI pipelines, HPC nodes without
  the package). Silently skipped; the rest of the workflow is unaffected.
- `Exception` — ngs-tracker is installed but registration fails at runtime (e.g. server
  unreachable, bad config). Logged as a warning so you are informed without aborting
  the workflow.
:::

:::{note}
Passing `log_file=log` (or including a `snakemake_log` file entry in `config.yaml`)
enables **automatic dry-run detection**. The client checks the log for `Finished job N.`
lines before registering. If none are found — because this was a dry-run (`-n`),
`--containerize`, `--touch`, or any other non-executing mode — registration is silently
skipped. No special-casing is needed in your `Snakefile`.

With `status="failed"` the run is registered even if no job finished, because its first
job may be the one that failed. It is only skipped if the log says it was a dry-run.
:::

**Attaching files to a run you created in advance**

If you create the run manually in the UI (to add notes, set the project, etc.)
before the analysis starts, you can have the client update that run and attach
files to it instead of creating a new one. Add `run_id` to your config block —
the value is the run ID shown in the URL on the run detail page:

```yaml
ngs_tracker:
  enabled: true
  base_url: "http://127.0.0.1:5000/api"
  run_id: 42          # update this existing run instead of creating a new one
  # project_id is not needed when run_id is set
  workflow_name: "rna-seq-pipeline"
  workflow_tag: "v2.1.0"
  files:
    - path: "results/qc/multiqc_report.html"
      type: qc
    - path: "logs/snakemake/*.log"
      type: snakemake_log
```

When `run_id` is present the client:

1. PATCHes the existing run — updating `status`, `description`, `tags`, `notes`,
   and runtime (parsed from the Snakemake log).
2. Attaches any files listed under `files`.

Fields you set in the UI (e.g. long-form notes written before the run) are only
overwritten if the same key is also present in the config YAML.

**Step 3 — just run**

```bash
snakemake --cores 8
```

The API key and current user are read automatically from
`~/.ngs-tracker/settings.json` — the same file NGS Tracker writes on first
startup. No environment variables are needed on a machine where NGS Tracker
has been started at least once.

If you need to override (e.g. running on an HPC node that doesn't share your
home directory), set:

```bash
export NGS_TRACKER_KEY="your-api-key"   # shown in Settings → REST API Key
export NGS_TRACKER_USER="alice"         # optional — overrides the stored user
```

The client prints progress to stderr prefixed with `[ngs-tracker]` and
**never raises an exception** — if the server is unreachable or a file is
missing the run continues normally and a warning is printed instead.

**Credential resolution order** (first match wins):

| | API key | User |
|--|---------|------|
| 1 | `NGS_TRACKER_KEY` env var | `NGS_TRACKER_USER` env var |
| 2 | `~/.ngs-tracker/settings.json` | `~/.ngs-tracker/settings.json` |
| 3 | `api_key:` in config YAML | `created_by:` in config YAML |

---

### Snakemake — manual (no install required)

If you prefer not to install the package, paste this directly into your
`Snakefile`:

```python
onsuccess:
    import os, requests, datetime
    _base = "http://127.0.0.1:5000/api"
    _hdrs = {"X-Api-Key": os.environ["NGS_TRACKER_KEY"]}
    run = requests.post(f"{_base}/runs", headers=_hdrs, json={
        "project_id": 3,                         # find on project page
        "workflow_name": "rna-seq-pipeline",
        "workflow_tag": config.get("workflow_tag", ""),
        "status": "completed",
    }).json()
    run_id = run["id"]
    for path, ftype, desc in [
        ("results/qc/multiqc_report.html", "qc",      "MultiQC report"),
        ("results/counts/all_counts.tsv",  "results", "Count matrix"),
        ("config/config.yaml",             "config",  "Pipeline config"),
    ]:
        requests.post(f"{_base}/runs/{run_id}/files", headers=_hdrs, json={
            "file_path": str(__import__("pathlib").Path(path).resolve()),
            "file_type": ftype,
            "description": desc,
        })

onerror:
    import os, requests
    requests.post("http://127.0.0.1:5000/api/runs",
        headers={"X-Api-Key": os.environ["NGS_TRACKER_KEY"]},
        json={"project_id": 3, "workflow_name": "rna-seq-pipeline",
              "status": "failed"})
```

### Nextflow — register a run on completion

Add a `workflow.onComplete` handler to your `main.nf`:

```groovy
// main.nf
def ngsBase    = "http://127.0.0.1:5000/api"
def ngsKey     = System.getenv("NGS_TRACKER_KEY") ?: ""
def ngsProject = 3   // set to your project ID

workflow.onComplete {
    def status = workflow.success ? "completed" : "failed"
    def payload = groovy.json.JsonOutput.toJson([
        project_id    : ngsProject,
        workflow_name : workflow.scriptName,
        workflow_tag  : workflow.manifest.version ?: "",
        workflow_system: "nextflow",
        status        : status,
        run_date      : workflow.complete.toString(),
        description   : params.description ?: "",
    ])
    def conn = new URL("${ngsBase}/runs").openConnection()
    conn.requestMethod = "POST"
    conn.setRequestProperty("Content-Type", "application/json")
    conn.setRequestProperty("X-Api-Key", ngsKey)
    conn.doOutput = true
    conn.outputStream.write(payload.bytes)
    conn.responseCode  // trigger the request
}
```

### SLURM job epilogue

Register a run from a SLURM job script's epilogue step:

```bash
#!/bin/bash
#SBATCH --job-name=chip-seq
#SBATCH --output=logs/%j.out

# ... pipeline commands ...

# Register the completed run
curl -s -X POST http://127.0.0.1:5000/api/runs \
  -H "X-Api-Key: $NGS_TRACKER_KEY" \
  -H "Content-Type: application/json" \
  -d "{
    \"project_id\": 3,
    \"workflow_name\": \"chip-seq-pipeline\",
    \"workflow_tag\": \"v1.3.0\",
    \"workflow_system\": \"snakemake\",
    \"status\": \"completed\",
    \"description\": \"SLURM job $SLURM_JOB_ID\"
  }"
```

### Python helper class

A reusable helper you can drop into any project:

```python
import requests
from datetime import datetime


class NGSTracker:
    def __init__(self, base_url: str, api_key: str):
        self.base = base_url.rstrip("/") + "/api"
        self.headers = {"X-Api-Key": api_key}

    def create_run(self, project_id: int, workflow_name: str, **kwargs) -> dict:
        payload = {
            "project_id": project_id,
            "workflow_name": workflow_name,
            "run_date": datetime.now().isoformat(),
            **kwargs,
        }
        resp = requests.post(f"{self.base}/runs", headers=self.headers, json=payload)
        resp.raise_for_status()
        return resp.json()

    def update_run(self, run_id: int, **kwargs) -> dict:
        resp = requests.patch(
            f"{self.base}/runs/{run_id}", headers=self.headers, json=kwargs
        )
        resp.raise_for_status()
        return resp.json()

    def get_runs(self, **filters) -> list[dict]:
        resp = requests.get(f"{self.base}/runs", headers=self.headers, params=filters)
        resp.raise_for_status()
        return resp.json()


# Usage
tracker = NGSTracker("http://127.0.0.1:5000", "your-api-key")

run = tracker.create_run(
    project_id=3,
    workflow_name="rna-seq-pipeline",
    workflow_tag="v2.1.0",
    status="running",
    tags=["RNA-seq"],
)
run_id = run["id"]

# Later, mark it done
tracker.update_run(run_id, status="completed", notes="All 12 samples passed QC.")
```
