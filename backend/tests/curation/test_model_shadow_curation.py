"""Admin model shadows: a second Codex model run beside an admin job, never applied."""

from __future__ import annotations


import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.models.database import Paper, PaperCurationJob
from backend.routers.codex_add_evals import StartCodexAddEvalsRequest
from backend.services.curation import job_policy as jobs_module
from backend.services.curation.job_policy import PI_SHADOW_TRIGGER
from backend.services.papers.curation_jobs import CodexPaperJobService
from backend.tests.curation.curation_patches import patch_everywhere
from backend.services.curation.callback_service import (
    CodexCurationCallbackService,
)


@compiles(ARRAY, "sqlite")
@compiles(JSONB, "sqlite")
def _jsonb_as_json(_element, _compiler, **_kw):
    return "JSON"


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Paper.__table__.create(engine)
    PaperCurationJob.__table__.create(engine)
    with Session(engine) as session:
        yield session


def _settings():
    return get_settings().model_copy(
        update={
            "codex_jobs_model": "gpt-6-luna",
            "codex_jobs_reasoning_effort": "medium",
        }
    )


def _enqueue(db, monkeypatch, **overrides):
    patch_everywhere(monkeypatch, "_git_revision", lambda: "b" * 40)
    patch_everywhere(monkeypatch, "_store_bootstrap_bundle", lambda *_a: "d" * 64)
    monkeypatch.setattr(CodexPaperJobService, "serialize", lambda _s, row, _st: row)
    values = {
        "kind": "add-evals",
        "paper_id": 42,
        "paper_route": "42",
        "paper_title": "Useful Paper",
        "requested_by": "admin-user",
        "settings": _settings(),
        "dispatch": False,
        "shadow_model": "gpt-6.2-sol",
    }
    values.update(overrides)
    return CodexPaperJobService().enqueue(db, **values)


def _shadow(db, primary):
    return (
        db.query(PaperCurationJob)
        .filter(PaperCurationJob.paired_job_id == primary.id)
        .one()
    )


def test_admin_job_queues_a_paired_shadow_on_the_requested_model(db, monkeypatch):
    primary = _enqueue(db, monkeypatch)
    shadow = _shadow(db, primary)

    assert primary.model == "gpt-6-luna"
    assert primary.trigger == "admin"
    assert shadow.model == "gpt-6.2-sol"
    assert shadow.reasoning_effort == "medium"
    assert shadow.runner == "codex"
    assert shadow.trigger == PI_SHADOW_TRIGGER
    assert shadow.status == "queued"
    assert shadow.context_snapshot is None


@pytest.mark.parametrize(
    "overrides",
    [{"trigger": "hf-daily-cron"}, {"kind": "resolve-model-paper"}],
)
def test_shadows_pair_only_admin_enrich_or_add_evals(db, monkeypatch, overrides):
    with pytest.raises(ValueError):
        _enqueue(db, monkeypatch, **overrides)


def test_shadow_model_must_be_an_openai_model_id():
    assert StartCodexAddEvalsRequest(paper_id=1, shadow_model="gpt-6.2-sol")
    for value in ("deepseek-ai/DeepSeek-V4", "gpt-6 sol", "GPT-6"):
        with pytest.raises(ValidationError):
            StartCodexAddEvalsRequest(paper_id=1, shadow_model=value)


def test_running_job_launches_its_shadow_from_the_same_context(db, monkeypatch):
    primary = _enqueue(db, monkeypatch)
    primary.status = "running"
    db.commit()
    monkeypatch.setattr(
        CodexCurationCallbackService,
        "context",
        lambda _self, _row, _s: {"job": {"id": "x"}, "paper": {"id": 42}},
    )
    launched = []
    service = CodexPaperJobService()
    monkeypatch.setattr(
        service, "_dispatch_row", lambda _db, _s, row: launched.append(row)
    )

    service._release_model_shadows(db, _settings(), primary)

    shadow = _shadow(db, primary)
    assert launched == [shadow]
    assert shadow.context_snapshot == {"paper": {"id": 42}}


@pytest.mark.parametrize("status", ["failed", "canceled", "completed"])
def test_shadow_of_a_job_that_never_ran_is_canceled(db, monkeypatch, status):
    primary = _enqueue(db, monkeypatch)
    primary.status = status
    db.commit()
    service = CodexPaperJobService()
    monkeypatch.setattr(
        service, "_dispatch_row", lambda *_a: pytest.fail("must not launch")
    )

    service._release_model_shadows(db, _settings(), primary)

    assert _shadow(db, primary).status == "canceled"


def test_queued_job_keeps_its_shadow_waiting(db, monkeypatch):
    primary = _enqueue(db, monkeypatch)
    CodexPaperJobService()._release_model_shadows(db, _settings(), primary)
    assert _shadow(db, primary).status == "queued"


def test_admin_completion_stores_the_diff_on_its_shadow(db, monkeypatch):
    primary = _enqueue(db, monkeypatch, kind="enrich-paper")
    shadow = _shadow(db, primary)
    primary.status = "completed"
    primary.proposal = {"enrich": {"task_ids": [1]}}
    shadow.status = "completed"
    shadow.context_snapshot = {"paper": {}}
    shadow.proposal = {"enrich": {"task_ids": []}}
    db.commit()

    CodexPaperJobService._record_pair_diff(db, primary)

    assert shadow.pair_diff["enrich"]["task_ids"]["codex_only"] == [1]


def test_canceled_shadow_gets_no_diff(db, monkeypatch):
    primary = _enqueue(db, monkeypatch)
    shadow = _shadow(db, primary)
    primary.status = "completed"
    shadow.status = "canceled"
    db.commit()

    CodexPaperJobService._record_pair_diff(db, primary)

    assert shadow.pair_diff is None


def test_model_shadow_does_not_fill_the_pi_pool(db, monkeypatch):
    primary = _enqueue(db, monkeypatch)
    _shadow(db, primary).status = "running"
    db.commit()
    settings = get_settings().model_copy(update={"curation_pi_shadow_max_active": 1})
    active = (
        db.query(PaperCurationJob)
        .filter(
            PaperCurationJob.trigger == PI_SHADOW_TRIGGER,
            PaperCurationJob.runner == "pi",
            PaperCurationJob.status.in_(jobs_module.ACTIVE_STATUSES),
        )
        .count()
    )
    assert active < settings.curation_pi_shadow_max_active


def test_release_rebind_keeps_the_shadow_model(db, monkeypatch):
    primary = _enqueue(db, monkeypatch)
    shadow = _shadow(db, primary)
    patch_everywhere(monkeypatch, "_git_revision", lambda: "e" * 40)

    CodexPaperJobService._bind_active_release(db, shadow, _settings())
    CodexPaperJobService._bind_active_release(db, primary, _settings())

    assert shadow.repository_sha == "e" * 40
    assert shadow.model == "gpt-6.2-sol"
    assert primary.model == "gpt-6-luna"


@pytest.mark.parametrize(
    ("kind", "thumbnail_url", "expected_status"),
    [
        ("enrich-paper", None, "queued"),
        ("enrich-paper", "/api/thumbnails/2601.00001.jpg", None),
        ("add-evals", None, None),
    ],
)
def test_admin_enrichment_queues_a_missing_thumbnail(
    db, monkeypatch, kind, thumbnail_url, expected_status
):
    paper = Paper(
        id=42,
        title="Useful Paper",
        source="arxiv",
        arxiv_id="2601.00001",
        thumbnail_url=thumbnail_url,
        is_latest_version=True,
    )
    db.add(paper)
    db.flush()

    row = _enqueue(db, monkeypatch, kind=kind, paper_id=paper.id, shadow_model=None)

    assert row.trigger == "admin"
    assert row.thumbnail_status == expected_status
