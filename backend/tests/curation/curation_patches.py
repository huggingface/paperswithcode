from types import SimpleNamespace

from backend.models.database import PaperCurationJob
from backend.services.curation import dispatcher as curation_dispatcher
from backend.services.curation import job_lifecycle as curation_job_lifecycle
from backend.services.curation import job_queue as curation_job_queue
from backend.services.curation import runner as curation_runner

CURATION_JOB_MODULES = (
    curation_runner,
    curation_job_queue,
    curation_dispatcher,
    curation_job_lifecycle,
)


def patch_everywhere(monkeypatch, name, value):
    """Patch ``name`` in every curation job module that imports it."""
    for module in CURATION_JOB_MODULES:
        if hasattr(module, name):
            monkeypatch.setattr(module, name, value)


JOB_ROW_DEFAULTS = {
    **{column.key: None for column in PaperCurationJob.__table__.columns},
    "trigger": "admin",
    "runner": "codex",
    "priority": 100,
    "policy_version": "admin-v1",
    "trace_status": "pending",
    "audit_status": "unreviewed",
}


def job_row(**fields):
    """A stand-in curation job with every column, defaulted like the model."""
    return SimpleNamespace(**{**JOB_ROW_DEFAULTS, **fields})
