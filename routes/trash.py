from flask import abort, flash, redirect, render_template, url_for

from config import db_log
from helpers import _delete_file, _project_files, _run_files, _script_files
from models import Project, ProjectScript, ResearchGroup, Researcher, WorkflowRun, db

_TRASH_MODELS = {
    "group": ResearchGroup,
    "researcher": Researcher,
    "project": Project,
    "run": WorkflowRun,
    "script": ProjectScript,
}


def _trash_label(type_key: str, record) -> str:
    if type_key in ("group", "researcher", "project"):
        return record.name
    if type_key == "run":
        return record.workflow_name
    if type_key == "script":
        return record.original_filename
    return str(record.id)


def _stored_files(type_key: str, record) -> list[str]:
    """Stored paths of all files that belong to a record and those below it."""
    if type_key == "group":
        return [p for r in record.researchers for p in _stored_files("researcher", r)]
    if type_key == "researcher":
        return [path for p in record.projects for path in _project_files(p)]
    if type_key == "project":
        return _project_files(record)
    if type_key == "run":
        return _run_files(record)
    return _script_files(record)


def _trash_hard_delete(type_key: str, record) -> None:
    paths = _stored_files(type_key, record)
    db.session.delete(record)
    db.session.commit()
    # Only once the records are gone, so that a failure leaves no broken links
    for path in paths:
        _delete_file(path)


def _trashed_parent(type_key: str, record) -> str:
    """The name of a trashed record above this one, or an empty string."""
    parents = []
    if type_key in ("run", "script"):
        record = record.project
        parents.append(record)
    if type_key in ("run", "script", "project"):
        record = record.researcher
        parents.append(record)
    if type_key != "group":
        parents.append(record.group)
    return next((p.name for p in parents if p.trashed), "")


def register(app):
    @app.route("/trash")
    def trash():
        items = {
            "groups": ResearchGroup.query.filter_by(trashed=True)
            .order_by(ResearchGroup.name)
            .all(),
            "researchers": Researcher.query.filter_by(trashed=True)
            .order_by(Researcher.name)
            .all(),
            "projects": Project.query.filter_by(trashed=True)
            .order_by(Project.name)
            .all(),
            "runs": WorkflowRun.query.filter_by(trashed=True)
            .order_by(WorkflowRun.run_date.desc())
            .all(),
            "scripts": ProjectScript.query.filter_by(trashed=True)
            .order_by(ProjectScript.original_filename)
            .all(),
        }
        total = sum(len(v) for v in items.values())
        return render_template("trash.html", items=items, total=total)

    @app.route("/trash/<type>/<int:id>/restore", methods=["POST"])
    def trash_restore(type, id):
        model = _TRASH_MODELS.get(type)
        if not model:
            abort(404)
        record = db.get_or_404(model, id)
        record.trashed = False
        db.session.commit()
        db_log("RESTORE", model.__name__, id, _trash_label(type, record))
        flash("Record restored.", "success")
        if parent := _trashed_parent(type, record):
            flash(
                f'It stays hidden until "{parent}" is restored from the trash too.',
                "warning",
            )
        return redirect(url_for("trash"))

    @app.route("/trash/<type>/<int:id>/delete", methods=["POST"])
    def trash_delete(type, id):
        model = _TRASH_MODELS.get(type)
        if not model:
            abort(404)
        record = db.get_or_404(model, id)
        label = _trash_label(type, record)
        _trash_hard_delete(type, record)
        db_log("DELETE", model.__name__, id, f"{label} (permanent)")
        flash("Record permanently deleted.", "success")
        return redirect(url_for("trash"))

    @app.route("/trash/empty", methods=["POST"])
    def trash_empty():
        for type_key, model in _TRASH_MODELS.items():
            for record in model.query.filter_by(trashed=True).all():
                label = _trash_label(type_key, record)
                rec_id = record.id
                _trash_hard_delete(type_key, record)
                db_log("DELETE", model.__name__, rec_id, f"{label} (permanent)")
        flash("Trash emptied.", "success")
        return redirect(url_for("trash"))
