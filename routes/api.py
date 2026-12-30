"""
REST API — /api/...

Authentication: pass the API key (shown in Settings) via the
  X-Api-Key  header  or  ?api_key=  query parameter.

Endpoints
---------
GET  /api/health              No auth. Returns {"status": "ok"}.
GET  /api/runs                List runs. Optional ?status=&project_id=&researcher_id=
GET  /api/runs/<id>           Single run.
POST /api/runs                Create a run.
PATCH /api/runs/<id>          Update status / notes / tags / backups / runtime.
POST /api/runs/<id>/files     Attach a file from disk to a run.
POST /api/runs/<id>/samples   Link samples to a run (from sample_info or explicit list).
GET  /api/projects            List projects.
GET  /api/researchers         List researchers.
"""

import json
import shutil
import uuid
from datetime import datetime
from functools import wraps
from pathlib import Path

from flask import jsonify, request
from werkzeug.utils import secure_filename

from config import db_log, get_api_key, get_storage_path, resolve_stored_path
from helpers import (
    _parse_mapping_rates,
    _parse_snakemake_config,
    _parse_snakemake_errors,
    _parse_snakemake_log,
    extract_samples_from_sample_info,
    find_duplicate_runs,
    link_samples_to_run,
)
from mageck import default_comparison_name, normalise_cutoff, parse_mageck_results
from models import (
    FILE_TYPES,
    AttachedFile,
    Project,
    Researcher,
    ResearchGroup,
    RUN_STATUSES,
    WorkflowRun,
    db,
    project_is_active,
    run_is_active,
)

# ── Auth ──────────────────────────────────────────────────────────────────────


def _require_api_key(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        key = request.headers.get("X-Api-Key") or request.args.get("api_key", "")
        if not key or key != get_api_key():
            return (
                jsonify({"error": "Unauthorized — provide a valid X-Api-Key header"}),
                401,
            )
        return f(*args, **kwargs)

    return decorated


# ── Serialisers ───────────────────────────────────────────────────────────────


def _run_dict(run: WorkflowRun) -> dict:
    return {
        "id": run.id,
        "project_id": run.project_id,
        "project": run.project.name,
        "researcher": run.project.researcher.name,
        "group": run.project.researcher.group.name,
        "workflow_name": run.workflow_name,
        "workflow_tag": run.workflow_tag or "",
        "workflow_system": run.workflow_system or "snakemake",
        "description": run.description or "",
        "status": run.status,
        "run_date": run.run_date.isoformat(),
        "tags": run.tag_list,
        "notes": run.notes or "",
        "backups": run.backups_list,
        "created_by": run.created_by or "",
        "runtime_seconds": run.runtime_seconds,
    }


def _project_dict(p: Project) -> dict:
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description or "",
        "researcher_id": p.researcher_id,
        "researcher": p.researcher.name,
        "group": p.researcher.group.name,
        "published": p.published,
        "publication_url": p.publication_url or "",
    }


def _researcher_dict(r: Researcher) -> dict:
    return {
        "id": r.id,
        "name": r.name,
        "email": r.email or "",
        "group_id": r.group_id,
        "group": r.group.name,
    }


def _file_dict(f: AttachedFile) -> dict:
    return {
        "id": f.id,
        "workflow_run_id": f.workflow_run_id,
        "original_filename": f.original_filename,
        "file_type": f.file_type,
        "type_label": f.type_label,
        "description": f.description or "",
        "uploaded_at": f.uploaded_at.isoformat(),
    }


# ── Validation ────────────────────────────────────────────────────────────────


def _text(value, label: str) -> str:
    """A text value as a string. Numbers are accepted, as YAML turns 1.2 into one."""
    if value is None:
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(f"{label} must be a string")
    return str(value)


def _run_fields(data) -> dict:
    """Validate the fields that creating and updating a run have in common.

    Returns the column values of the fields present in data.
    Raises ValueError with a message for the client.
    """
    fields = {}
    for name in ("workflow_name", "workflow_tag", "workflow_system", "created_by"):
        if name in data:
            fields[name] = _text(data[name], f"'{name}'").strip()
    for name in ("description", "notes"):
        if name in data:
            fields[name] = _text(data[name], f"'{name}'")

    if "status" in data:
        if data["status"] not in list(RUN_STATUSES):
            raise ValueError(
                f"Invalid status '{data['status']}'. Choose from: {list(RUN_STATUSES)}"
            )
        fields["status"] = data["status"]

    if "tags" in data:
        tags = data["tags"]
        if isinstance(tags, list):
            fields["tags"] = ",".join(_text(t, "Each tag") for t in tags)
        else:
            fields["tags"] = _text(tags, "'tags'")

    if "backups" in data:
        backups = [] if data["backups"] is None else data["backups"]
        if not isinstance(backups, list):
            raise ValueError("'backups' must be a list of objects")
        records = []
        for b in backups:
            location = b.get("location") if isinstance(b, dict) else None
            if not isinstance(location, str) or not location.strip():
                raise ValueError(
                    "Each backup must be an object with a 'location' and an optional "
                    '\'path\', e.g. {"location": "RCS", "path": "/rcs/run1"}'
                )
            path = _text(b.get("path"), "The 'path' of a backup")
            records.append({"location": location.strip(), "path": path.strip()})
        fields["backups"] = json.dumps(records)

    if "runtime_seconds" in data:
        seconds = data["runtime_seconds"]
        if seconds is not None:
            try:
                seconds = float(_text(seconds, "'runtime_seconds'"))
            except (ValueError, OverflowError):
                seconds = -1
            if not 0 <= seconds < 2**31:  # also refuses NaN
                raise ValueError("'runtime_seconds' must be a number of seconds")
            seconds = int(seconds)
        fields["runtime_seconds"] = seconds
    return fields


def _json_object() -> dict:
    """The JSON object in the request body, or an empty one without a body."""
    if not request.get_data():
        return {}
    data = request.get_json(force=True, silent=True)
    if not isinstance(data, dict):
        raise ValueError("Request body must be a JSON object")
    return data


# ── Routes ────────────────────────────────────────────────────────────────────


def register(app):
    # ── Health ────────────────────────────────────────────────────────────────

    @app.route("/api/health")
    def api_health():
        return jsonify({"status": "ok"})

    # ── Runs — list ───────────────────────────────────────────────────────────

    @app.route("/api/runs")
    @_require_api_key
    def api_runs_list():
        from datetime import timedelta

        q = WorkflowRun.query.filter(run_is_active())
        if status := request.args.get("status"):
            q = q.filter_by(status=status)
        if pid := request.args.get("project_id", type=int):
            q = q.filter_by(project_id=pid)
        if rid := request.args.get("researcher_id", type=int):
            q = q.join(Project).filter(Project.researcher_id == rid)
        if df_str := request.args.get("date_from", "").strip():
            try:
                df = datetime.strptime(df_str, "%Y-%m-%d")
                q = q.filter(WorkflowRun.run_date >= df)
            except ValueError:
                return jsonify({"error": "Invalid date_from — use YYYY-MM-DD"}), 400
        if dt_str := request.args.get("date_to", "").strip():
            try:
                dt = datetime.strptime(dt_str, "%Y-%m-%d") + timedelta(days=1)
                q = q.filter(WorkflowRun.run_date < dt)
            except ValueError:
                return jsonify({"error": "Invalid date_to — use YYYY-MM-DD"}), 400
        runs = q.order_by(WorkflowRun.run_date.desc()).all()
        return jsonify([_run_dict(r) for r in runs])

    # ── Runs — single ─────────────────────────────────────────────────────────

    @app.route("/api/runs/<int:id>")
    @_require_api_key
    def api_run_get(id):
        run = db.get_or_404(WorkflowRun, id)
        return jsonify(_run_dict(run))

    # ── Runs — create ─────────────────────────────────────────────────────────

    @app.route("/api/runs", methods=["POST"])
    @_require_api_key
    def api_run_create():
        try:
            data = _json_object()
            fields = _run_fields(data)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        # Resolve project — accept project_id (int) or project name (str)
        project_id = data.get("project_id")
        if not project_id and data.get("project"):
            p = Project.query.filter(
                Project.name == data["project"], project_is_active()
            ).first()
            if not p:
                return jsonify({"error": f"Project '{data['project']}' not found"}), 404
            project_id = p.id
        if not project_id:
            return jsonify({"error": "'project_id' or 'project' name is required"}), 400

        if not db.session.get(Project, project_id):
            return jsonify({"error": f"Project {project_id} not found"}), 404
        # A run added to it would not show up anywhere
        if not Project.query.filter(
            Project.id == project_id, project_is_active()
        ).first():
            return jsonify({"error": f"Project {project_id} is in the trash"}), 404

        defaults = {
            "workflow_name": "",
            "workflow_system": "snakemake",
            "status": "completed",
            "backups": "[]",
        }
        run = WorkflowRun(project_id=project_id, **{**defaults, **fields})

        if "run_date" in data:
            try:
                run.run_date = datetime.fromisoformat(data["run_date"])
            except (ValueError, TypeError):
                return (
                    jsonify(
                        {
                            "error": "Invalid run_date — use ISO 8601 (e.g. 2025-06-14T09:00:00)"
                        }
                    ),
                    400,
                )

        db.session.add(run)
        db.session.commit()
        db_log("CREATE", "WorkflowRun", run.id, f"{run.workflow_name} via API")
        from notifier import send_run_notification

        send_run_notification(run)
        resp = _run_dict(run)
        duplicates = find_duplicate_runs(
            run.project_id,
            run.workflow_name,
            run.run_date,
            exclude_id=run.id,
            description=run.description or "",
            sample_names={rs.sample.name for rs in run.run_samples},
        )
        if duplicates:
            resp["duplicate_warning"] = True
            resp["duplicate_of"] = [r.id for r in duplicates]
        return jsonify(resp), 201

    # ── Runs — update ─────────────────────────────────────────────────────────

    @app.route("/api/runs/<int:id>", methods=["PATCH"])
    @_require_api_key
    def api_run_update(id):
        run = db.get_or_404(WorkflowRun, id)
        try:
            fields = _run_fields(_json_object())
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        status_changed = fields.get("status", run.status) != run.status
        for name in (
            "status",
            "description",
            "notes",
            "workflow_tag",
            "tags",
            "backups",
            "runtime_seconds",
        ):
            if name in fields:
                setattr(run, name, fields[name])

        db.session.commit()
        db_log("UPDATE", "WorkflowRun", run.id, f"{run.workflow_name} via API")
        if status_changed:
            from notifier import send_run_notification

            send_run_notification(run)
        return jsonify(_run_dict(run))

    # ── Files — attach from disk path ─────────────────────────────────────────

    @app.route("/api/runs/<int:id>/files", methods=["POST"])
    @_require_api_key
    def api_run_attach_file(id):
        run = db.get_or_404(WorkflowRun, id)
        data = request.get_json(force=True, silent=True) or {}

        file_path = data.get("file_path", "").strip()
        if not file_path:
            return jsonify({"error": "'file_path' is required"}), 400

        src = Path(file_path)
        if not src.exists():
            return jsonify({"error": f"File not found: {file_path}"}), 400
        if not src.is_file():
            return jsonify({"error": f"Path is not a file: {file_path}"}), 400

        file_type = data.get("file_type", "other")
        if file_type not in FILE_TYPES:
            return (
                jsonify(
                    {
                        "error": f"Invalid file_type '{file_type}'. "
                        f"Choose from: {list(FILE_TYPES)}"
                    }
                ),
                400,
            )

        description = data.get("description", "").strip()

        if file_type == "mageck_results":
            try:
                cutoff_column, cutoff_value = normalise_cutoff(
                    data.get("cutoff_column"), data.get("cutoff_value")
                )
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400

        run_dir = get_storage_path() / "runs" / str(id)
        run_dir.mkdir(parents=True, exist_ok=True)

        original_name = secure_filename(src.name)
        stored_path = run_dir / f"{uuid.uuid4().hex}_{original_name}"
        shutil.copy2(src, stored_path)

        runtime_updated = False
        run_errors: list[str] = []
        if file_type == "config":
            parsed_config = _parse_snakemake_config(stored_path)
        elif file_type == "mapping_rates":
            parsed_config = _parse_mapping_rates(stored_path)
        elif file_type == "mageck_results":
            parsed_config = parse_mageck_results(
                stored_path,
                cutoff_column,
                cutoff_value,
                (data.get("comparison") or "").strip()
                or default_comparison_name(original_name),
            )
        elif file_type == "snakemake_log":
            parsed_config = None
            secs = _parse_snakemake_log(stored_path)
            if secs is not None and run.runtime_seconds is None:
                run.runtime_seconds = secs
                runtime_updated = True
            if run.status == "failed":
                run_errors = _parse_snakemake_errors(stored_path)
        else:
            parsed_config = None

        attached = AttachedFile(
            workflow_run_id=id,
            original_filename=original_name,
            stored_path=str(stored_path),
            file_type=file_type,
            description=description,
            parsed_config=parsed_config,
        )
        db.session.add(attached)
        db.session.flush()
        db_log(
            "CREATE",
            "AttachedFile",
            attached.id,
            f"{original_name} [{file_type}] on run id={id} via API",
        )
        db.session.commit()
        if runtime_updated or run_errors:
            from notifier import send_run_notification

            send_run_notification(run, errors=run_errors)
        result = _file_dict(attached)
        if file_type == "mageck_results" and not parsed_config:
            result["warning"] = (
                "Could not parse as a MAGeCK gene summary (RRA); stored without hits"
            )
        return jsonify(result), 201

    # ── Samples — link from sample_info or explicit list ─────────────────────

    @app.route("/api/runs/<int:id>/samples", methods=["POST"])
    @_require_api_key
    def api_run_link_samples(id):
        run = db.get_or_404(WorkflowRun, id)

        raw_body = request.get_data()
        data = request.get_json(silent=True)
        if raw_body and data is None:
            return jsonify({"error": "Invalid JSON body"}), 400
        if data is None:
            data = {}
        if not isinstance(data, dict):
            return jsonify({"error": "Request body must be a JSON object"}), 400

        prefix = data.get("prefix", "")
        prefix = prefix.strip() if isinstance(prefix, str) else ""

        if "samples" in data:
            raw_samples = data.get("samples")
            if not isinstance(raw_samples, list):
                return jsonify({"error": "'samples' must be a list of objects"}), 400
            candidates = []
            for s in raw_samples:
                if not isinstance(s, dict):
                    continue
                name = s.get("name")
                if not isinstance(name, str):
                    continue
                name = name.strip()
                if not name:
                    continue
                candidates.append(
                    {"name": name, "description": str(s.get("description", "")).strip()}
                )
        else:
            candidates = None
            # Newest first, so a stale earlier sample_info file isn't picked
            # over one attached after re-registering an existing run.
            sample_info_files = [
                f for f in run.attached_files if f.file_type == "sample_info"
            ]
            for f in reversed(sample_info_files):
                stored = resolve_stored_path(f.stored_path)
                if stored.exists():
                    extracted = extract_samples_from_sample_info(
                        run.workflow_name, stored
                    )
                    if extracted:
                        candidates = extracted
                        break
            if candidates is None:
                if not sample_info_files:
                    return (
                        jsonify({"error": "Run has no 'sample_info' attachment"}),
                        400,
                    )
                return (
                    jsonify(
                        {
                            "error": "Could not extract samples from the run's "
                            "sample_info file(s) — unsupported format or unparseable file"
                        }
                    ),
                    400,
                )

        if prefix:
            candidates = [
                {"name": f"{prefix}{c['name']}", "description": c["description"]}
                for c in candidates
            ]

        if not candidates:
            return jsonify({"error": "No samples to link"}), 400

        result = link_samples_to_run(run, run.project, candidates)
        return (
            jsonify(
                {
                    "run_id": run.id,
                    "linked": result["linked"],
                    "created": result["created"],
                    "samples": result["samples"],
                }
            ),
            201,
        )

    # ── Projects ──────────────────────────────────────────────────────────────

    @app.route("/api/projects")
    @_require_api_key
    def api_projects_list():
        projects = (
            Project.query.filter_by(trashed=False)
            .join(Researcher)
            .filter(Researcher.trashed == False)
            .join(ResearchGroup)
            .filter(ResearchGroup.trashed == False)
            .order_by(ResearchGroup.name, Researcher.name, Project.name)
            .all()
        )
        return jsonify([_project_dict(p) for p in projects])

    # ── Researchers ───────────────────────────────────────────────────────────

    @app.route("/api/researchers")
    @_require_api_key
    def api_researchers_list():
        researchers = (
            Researcher.query.filter_by(trashed=False)
            .join(ResearchGroup)
            .filter(ResearchGroup.trashed == False)
            .order_by(ResearchGroup.name, Researcher.name)
            .all()
        )
        return jsonify([_researcher_dict(r) for r in researchers])
