import json
import math

from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timezone
from pathlib import Path

db = SQLAlchemy()


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ResearchGroup(db.Model):
    __tablename__ = "research_group"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)
    description = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime, default=_now)
    trashed = db.Column(db.Boolean, default=False, nullable=False)
    researchers = db.relationship(
        "Researcher",
        backref="group",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="Researcher.name",
    )

    @property
    def project_count(self):
        return sum(
            1
            for r in self.researchers
            if not r.trashed
            for p in r.projects
            if not p.trashed
        )

    @property
    def run_count(self):
        return sum(
            1
            for r in self.researchers
            if not r.trashed
            for p in r.projects
            if not p.trashed
            for run in p.workflow_runs
            if not run.trashed
        )


class Researcher(db.Model):
    __tablename__ = "researcher"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(150), default="")
    slack_user_id = db.Column(db.String(20), default="")
    group_id = db.Column(db.Integer, db.ForeignKey("research_group.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=_now)
    trashed = db.Column(db.Boolean, default=False, nullable=False)
    projects = db.relationship(
        "Project",
        backref="researcher",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="Project.name",
    )


class Project(db.Model):
    __tablename__ = "project"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, default="")
    researcher_id = db.Column(
        db.Integer, db.ForeignKey("researcher.id"), nullable=False
    )
    created_at = db.Column(db.DateTime, default=_now)
    published = db.Column(db.Boolean, default=False)
    publication_url = db.Column(db.String(500), default="")
    trashed = db.Column(db.Boolean, default=False, nullable=False)
    workflow_runs = db.relationship(
        "WorkflowRun",
        backref="project",
        lazy=True,
        cascade="all, delete-orphan",
    )
    samples = db.relationship(
        "Sample",
        backref="project",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="Sample.name",
    )
    scripts = db.relationship(
        "ProjectScript",
        backref="project",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="ProjectScript.uploaded_at",
    )

    @property
    def sorted_runs(self):
        return sorted(
            (r for r in self.workflow_runs if not r.trashed),
            key=lambda r: r.run_date,
            reverse=True,
        )


class CrisprLibrary(db.Model):
    __tablename__ = "crispr_library"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False, unique=True)
    genome = db.Column(db.String(100), default="")
    addgene_id = db.Column(db.String(50), default="")
    publication_url = db.Column(db.String(500), default="")

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "genome": self.genome,
            "addgene_id": self.addgene_id,
            "publication_url": self.publication_url,
        }


SCRIPT_LANGUAGES = {
    ".py": "Python",
    ".r": "R",
    ".R": "R",
    ".sh": "Shell",
    ".bash": "Bash",
    ".pl": "Perl",
    ".m": "MATLAB",
    ".jl": "Julia",
    ".nb": "Jupyter",
    ".ipynb": "Jupyter",
}

SCRIPT_LANGUAGE_COLORS = {
    "Python": "primary",
    "R": "danger",
    "Shell": "secondary",
    "Bash": "secondary",
    "Perl": "warning",
    "MATLAB": "warning",
    "Julia": "success",
    "Jupyter": "info",
}

SCRIPT_LANGUAGE_ICONS = {
    "Python": "devicon-python-plain",
    "R": "devicon-r-plain colored",
    "Shell": "devicon-bash-plain",
    "Bash": "devicon-bash-plain",
    "Perl": "devicon-perl-plain",
    "MATLAB": "devicon-matlab-plain colored",
    "Julia": "devicon-julia-plain colored",
    "Jupyter": "devicon-jupyter-plain colored",
}

SCRIPT_LANGUAGE_ICON_STYLES = {
    "Python": "color:#3776AB",
}


class ProjectScript(db.Model):
    __tablename__ = "project_script"
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False)
    original_filename = db.Column(db.String(255), nullable=False)
    stored_path = db.Column(db.String(500), nullable=False)
    language = db.Column(db.String(50), default="")
    description = db.Column(db.Text, default="")  # Markdown, rendered via .md-content
    shared_storage_path = db.Column(db.String(500), default="")
    uploaded_at = db.Column(db.DateTime, default=_now)
    trashed = db.Column(db.Boolean, default=False, nullable=False)
    created_by = db.Column(db.String(100), default="")
    version_number = db.Column(db.Integer, default=1, nullable=False)
    output_files = db.relationship(
        "ScriptOutputFile",
        backref="script",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="ScriptOutputFile.uploaded_at",
    )
    versions = db.relationship(
        "ScriptVersion",
        backref="script",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="ScriptVersion.version_number.desc()",
    )

    @property
    def language_color(self):
        return SCRIPT_LANGUAGE_COLORS.get(self.language, "secondary")

    @property
    def language_icon(self):
        return SCRIPT_LANGUAGE_ICONS.get(self.language, "")

    @property
    def language_icon_style(self):
        return SCRIPT_LANGUAGE_ICON_STYLES.get(self.language, "")


class ScriptVersion(db.Model):
    """An older (archived) version of a ProjectScript file."""

    __tablename__ = "script_version"
    id = db.Column(db.Integer, primary_key=True)
    script_id = db.Column(
        db.Integer, db.ForeignKey("project_script.id"), nullable=False
    )
    version_number = db.Column(db.Integer, nullable=False)
    original_filename = db.Column(db.String(255), nullable=False)
    stored_path = db.Column(db.String(500), nullable=False)
    uploaded_at = db.Column(db.DateTime, nullable=False)
    uploaded_by = db.Column(db.String(100), default="")


class ScriptOutputFile(db.Model):
    __tablename__ = "script_output_file"
    id = db.Column(db.Integer, primary_key=True)
    script_id = db.Column(
        db.Integer, db.ForeignKey("project_script.id"), nullable=False
    )
    original_filename = db.Column(db.String(255), nullable=False)
    stored_path = db.Column(db.String(500), nullable=False)
    description = db.Column(db.String(255), default="")
    uploaded_at = db.Column(db.DateTime, default=_now)

    _IMAGE_EXTENSIONS = {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".svg",
        ".tif",
        ".tiff",
    }

    @property
    def is_image(self):
        return Path(self.original_filename).suffix.lower() in self._IMAGE_EXTENSIONS

    @property
    def is_pdf(self):
        return Path(self.original_filename).suffix.lower() == ".pdf"

    @property
    def is_viewable(self):
        return self.is_image or self.is_pdf


FILE_TYPES = {
    "config": ("Config", "primary"),
    "sample_info": ("Sample Info", "success"),
    "qc": ("QC", "info"),
    "results": ("Results", "purple"),
    "mapping_rates": ("Mapping Rates", "teal"),
    "mageck_results": ("MAGeCK Results", "danger"),
    "snakemake_log": ("Snakemake Log", "warning"),
    "other": ("Other", "secondary"),
}

BACKUP_LOCATIONS = ["Local", "RCS", "RFS"]


RUN_STATUSES = {
    "completed": ("Completed", "success"),
    "running": ("Running", "warning"),
    "pending": ("Pending", "secondary"),
    "failed": ("Failed", "danger"),
}


def _readable_backups(stored: str) -> list[dict]:
    """Parse the backups column, tolerating records that lack a location or path.

    The API accepted any JSON here before it validated it.
    """
    try:
        records = json.loads(stored or "[]")
    except ValueError:
        return []
    if not isinstance(records, list):
        return []
    result = []
    for b in records:
        if isinstance(b, str):
            b = {"location": b}
        if isinstance(b, dict) and b.get("location"):
            result.append(
                {**b, "location": str(b["location"]), "path": str(b.get("path") or "")}
            )
    return result


class WorkflowRun(db.Model):
    __tablename__ = "workflow_run"
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False)
    workflow_name = db.Column(db.String(150), nullable=False)
    workflow_tag = db.Column(db.String(50), default="")
    genome = db.Column(db.String(100), default="")
    genome_release = db.Column(db.String(50), default="")
    description = db.Column(db.Text, default="")
    trashed = db.Column(db.Boolean, default=False, nullable=False)
    created_by = db.Column(db.String(100), default="")
    status = db.Column(db.String(20), default="completed", nullable=False)
    run_date = db.Column(db.DateTime, default=_now)
    notes = db.Column(db.Text, default="")
    backup_local = db.Column(db.Boolean, default=False)
    backup_local_path = db.Column(db.String(500), default="")
    backup_rcs = db.Column(db.Boolean, default=False)
    backup_rcs_path = db.Column(db.String(500), default="")
    backup_rfs = db.Column(db.Boolean, default=False)
    backup_rfs_path = db.Column(db.String(500), default="")
    backups = db.Column(db.Text, nullable=True)  # JSON list of {location, path}
    shared_storage_path = db.Column(db.String(500), default="")
    workflow_system = db.Column(db.String(20), default="snakemake")
    tags = db.Column(db.String(500), default="")
    runtime_seconds = db.Column(db.Integer, nullable=True)
    crispr_library = db.Column(db.String(200), default="")
    sample_sheet = db.relationship(
        "SampleSheet",
        backref="run",
        uselist=False,
        cascade="all, delete-orphan",
    )
    run_samples = db.relationship(
        "RunSample",
        back_populates="run",
        cascade="all, delete-orphan",
    )
    attached_files = db.relationship(
        "AttachedFile",
        backref="run",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="AttachedFile.uploaded_at",
    )

    @property
    def status_label(self):
        return RUN_STATUSES.get(self.status, ("Unknown", "secondary"))[0]

    @property
    def status_color(self):
        return RUN_STATUSES.get(self.status, ("Unknown", "secondary"))[1]

    @property
    def tag_list(self):
        return (
            [t.strip() for t in self.tags.split(",") if t.strip()] if self.tags else []
        )

    @property
    def backups_list(self) -> list[dict]:
        if self.backups is not None:
            return _readable_backups(self.backups)
        # Fall back to legacy columns for records not yet migrated
        result = []
        if self.backup_local:
            result.append({"location": "Local", "path": self.backup_local_path or ""})
        if self.backup_rcs:
            result.append({"location": "RCS", "path": self.backup_rcs_path or ""})
        if self.backup_rfs:
            result.append({"location": "RFS", "path": self.backup_rfs_path or ""})
        return result

    @property
    def runtime_display(self) -> str:
        if self.runtime_seconds is None:
            return ""
        s = int(self.runtime_seconds)
        h, rem = divmod(s, 3600)
        m, sec = divmod(rem, 60)
        if h:
            return f"{h}h {m}m {sec}s"
        if m:
            return f"{m}m {sec}s"
        return f"{sec}s"

    @property
    def backup_labels(self) -> list[str]:
        return [b["location"] for b in self.backups_list]


class SampleSheet(db.Model):
    __tablename__ = "sample_sheet"
    id = db.Column(db.Integer, primary_key=True)
    workflow_run_id = db.Column(
        db.Integer, db.ForeignKey("workflow_run.id"), nullable=False, unique=True
    )
    original_filename = db.Column(db.String(255), nullable=False)
    stored_path = db.Column(db.String(500), nullable=False)
    uploaded_at = db.Column(db.DateTime, default=_now)
    csv_data = db.Column(db.Text, nullable=True)  # JSON list-of-lists (header + rows)


def _is_mapping_rates(data: dict) -> bool:
    samples, rates = data.get("samples"), data.get("rates")
    return (
        isinstance(samples, list)
        and isinstance(rates, list)
        and len(samples) == len(rates)
        # NaN and infinity would break the chart
        and all(isinstance(r, (int, float)) and math.isfinite(r) for r in rates)
    )


def _is_mageck_results(data: dict) -> bool:
    return all(
        isinstance(data.get(direction), list)
        and all(
            isinstance(hit, dict) and isinstance(hit.get("gene"), str) and hit["gene"]
            for hit in data[direction]
        )
        for direction in ("enriched", "depleted")
    )


def _is_config(data: dict) -> bool:
    # A config can hold anything, so only refuse exactly what the other types store
    return set(data) != {"samples", "rates"} and not (
        {"comparison", "cutoff_column", "n_genes", "enriched", "depleted"} <= set(data)
    )


# The file types with parsed data, and how to recognise data of that type
_PARSED_DATA_CHECKS = {
    "config": _is_config,
    "mapping_rates": _is_mapping_rates,
    "mageck_results": _is_mageck_results,
}


class AttachedFile(db.Model):
    __tablename__ = "attached_file"
    id = db.Column(db.Integer, primary_key=True)
    workflow_run_id = db.Column(
        db.Integer, db.ForeignKey("workflow_run.id"), nullable=False
    )
    original_filename = db.Column(db.String(255), nullable=False)
    stored_path = db.Column(db.String(500), nullable=False)
    file_type = db.Column(db.String(50), default="other")
    description = db.Column(db.String(255), default="")
    uploaded_at = db.Column(db.DateTime, default=_now)
    parsed_config = db.Column(db.Text, nullable=True)  # JSON; only set for config files

    _IMAGE_EXTENSIONS = {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".svg",
        ".webp",
        ".bmp",
        ".tiff",
        ".tif",
    }

    @property
    def is_image(self):
        return Path(self.original_filename).suffix.lower() in self._IMAGE_EXTENSIONS

    @property
    def is_pdf(self):
        return Path(self.original_filename).suffix.lower() == ".pdf"

    @property
    def is_viewable(self):
        return self.is_image or self.is_pdf

    @property
    def type_label(self):
        return FILE_TYPES.get(self.file_type, ("Other", "secondary"))[0]

    @property
    def type_color(self):
        return FILE_TYPES.get(self.file_type, ("Other", "secondary"))[1]

    @property
    def config_dict(self):
        """The data parsed from the file, or None if there is none for its type.

        Older versions kept the data of the previous type when the type of a
        file was changed, so the data may belong to another type.
        """
        if not self.parsed_config:
            return None
        import json

        data = json.loads(self.parsed_config)
        if not isinstance(data, dict):
            return None
        is_type = _PARSED_DATA_CHECKS.get(self.file_type)
        return data if is_type and is_type(data) else None


class Sample(db.Model):
    __tablename__ = "sample"
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False)
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.String(500), default="")
    created_at = db.Column(db.DateTime, default=_now)
    run_samples = db.relationship(
        "RunSample",
        back_populates="sample",
        cascade="all, delete-orphan",
    )

    @property
    def sorted_runs(self):
        return sorted(
            self.run_samples,
            key=lambda rs: rs.run.run_date,
            reverse=True,
        )


class RunSample(db.Model):
    __tablename__ = "run_sample"
    id = db.Column(db.Integer, primary_key=True)
    run_id = db.Column(db.Integer, db.ForeignKey("workflow_run.id"), nullable=False)
    sample_id = db.Column(db.Integer, db.ForeignKey("sample.id"), nullable=False)
    run = db.relationship("WorkflowRun", back_populates="run_samples")
    sample = db.relationship("Sample", back_populates="run_samples")


# ── Trash ─────────────────────────────────────────────────────────────────────
#
# Trashing a record does not flag the records below it, so that restoring it
# brings back exactly what was there. Queries use these filters to leave out
# records with a trashed parent as well.


def researcher_is_active():
    """Filter: neither the researcher nor their group is in the trash."""
    groups = db.select(ResearchGroup.id).where(ResearchGroup.trashed == False)
    return db.and_(Researcher.trashed == False, Researcher.group_id.in_(groups))


def project_is_active():
    """Filter: neither the project nor anything above it is in the trash."""
    researchers = db.select(Researcher.id).where(researcher_is_active())
    return db.and_(Project.trashed == False, Project.researcher_id.in_(researchers))


def _in_active_project(column):
    return column.in_(db.select(Project.id).where(project_is_active()))


def run_is_active():
    """Filter: neither the run nor anything above it is in the trash."""
    return db.and_(
        WorkflowRun.trashed == False, _in_active_project(WorkflowRun.project_id)
    )


def script_is_active():
    """Filter: neither the script nor anything above it is in the trash."""
    return db.and_(
        ProjectScript.trashed == False, _in_active_project(ProjectScript.project_id)
    )


def sample_is_active():
    """Filter: the project of the sample is not in the trash, nor its parents."""
    return _in_active_project(Sample.project_id)


def active_files():
    """Query: attached files of active runs."""
    runs = db.select(WorkflowRun.id).where(run_is_active())
    return AttachedFile.query.filter(AttachedFile.workflow_run_id.in_(runs))


def active_scripts():
    """Query: active scripts."""
    return ProjectScript.query.filter(script_is_active())


def active_script_outputs():
    """Query: output files of active scripts."""
    scripts = db.select(ProjectScript.id).where(script_is_active())
    return ScriptOutputFile.query.filter(ScriptOutputFile.script_id.in_(scripts))
