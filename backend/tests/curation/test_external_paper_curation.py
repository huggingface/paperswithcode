"""New external papers get one queued enrich-paper -> add-evals workflow."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import JSON, Column, Integer, MetaData, String, Table, create_engine
from sqlalchemy.orm import Session

from backend.models.database import (
    Paper,
    PaperCurationBootstrapBundle,
    PaperCurationJob,
    PaperCurationSchedulerState,
    PaperCurationWorkflow,
)
from backend.services.curation.job_policy import THUMBNAIL_ARTWORK_POLICY_VERSION
from backend.services.papers.curation_jobs import CodexPaperJobService
from backend.services.external_paper_curation_service import (
    EXTERNAL_PAPER_POLICY_VERSION,
    enqueue_external_paper_curation,
    enqueue_missing_thumbnail_artwork,
    enqueue_trending_thumbnail_artwork,
    has_live_thumbnail_artwork_job,
    retry_failed_thumbnail_handoffs,
)
from backend.services.external_resource_service import (
    ExternalResourceInput,
    ExternalResourceService,
)

SETTINGS = SimpleNamespace(
    codex_jobs_enabled=False,
    codex_jobs_model="gpt-test",
    codex_jobs_reasoning_effort="high",
    codex_jobs_cli_version="0.0.0",
)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    metadata = MetaData()
    for model in (
        Paper,
        PaperCurationBootstrapBundle,
        PaperCurationJob,
        PaperCurationWorkflow,
        PaperCurationSchedulerState,
    ):
        columns = []
        for column in model.__table__.columns:
            kind = column.type
            if kind.__class__.__name__ == "JSONB":
                kind = JSON()
            elif kind.__class__.__name__ in {"ARRAY", "TSVECTOR", "Vector"}:
                kind = String()
            elif column.primary_key and kind.__class__.__name__ == "BigInteger":
                kind = Integer()
            default = column.server_default if column.name.endswith("_at") else None
            columns.append(
                Column(
                    column.name,
                    kind,
                    primary_key=column.primary_key,
                    server_default=default,
                )
            )
        Table(model.__tablename__, metadata, *columns)
    metadata.create_all(engine)
    with Session(engine, autoflush=False) as session:
        yield session
    engine.dispose()


def _paper(db, *, number=1, source="external"):
    paper = Paper(
        id=number,
        arxiv_id=None if source == "external" else f"2610.{number:05}",
        title=f"Release {number}",
        source=source,
        source_url=f"https://huggingface.co/org/model-{number}",
        is_latest_version=True,
    )
    db.add(paper)
    db.flush()
    return paper


def _enqueue(db, paper):
    return enqueue_external_paper_curation(
        db, paper, settings=SETTINGS, jobs=CodexPaperJobService()
    )


def test_new_external_paper_queues_one_admin_lane_workflow(db):
    paper = _paper(db)

    assert _enqueue(db, paper) is True
    db.commit()

    workflow = db.query(PaperCurationWorkflow).one()
    job = db.query(PaperCurationJob).one()
    assert workflow.paper_id == paper.id
    assert workflow.policy_version == EXTERNAL_PAPER_POLICY_VERSION
    assert workflow.status == "queued"
    assert job.kind == "enrich-paper"
    assert job.status == "queued"
    assert job.trigger == "admin"
    assert job.policy_version == EXTERNAL_PAPER_POLICY_VERSION
    assert job.parent_workflow_id == workflow.id
    assert job.requested_by == "external-paper-created"
    assert job.paper_route == str(paper.id)
    assert job.priority == 50


def test_external_paper_is_queued_once(db):
    paper = _paper(db)
    assert _enqueue(db, paper) is True
    db.commit()
    db.query(PaperCurationWorkflow).update({"status": "completed"})
    db.query(PaperCurationJob).update({"status": "completed"})
    db.commit()

    assert _enqueue(db, paper) is False
    assert db.query(PaperCurationWorkflow).count() == 1


def test_arxiv_papers_are_not_queued(db):
    assert _enqueue(db, _paper(db, source="arxiv")) is False
    assert db.query(PaperCurationJob).count() == 0


@pytest.mark.parametrize(
    ("workflow_status", "job_status"),
    [("running", None), ("deferred", None), (None, "queued"), (None, "running")],
)
def test_live_curation_work_is_not_duplicated(db, workflow_status, job_status):
    paper = _paper(db)
    if workflow_status:
        db.add(
            PaperCurationWorkflow(
                id=uuid.uuid4(),
                paper_id=paper.id,
                cohort_date=date(2026, 10, 18),
                cohort_order=0,
                policy_version="hf-trending-v1",
                status=workflow_status,
            )
        )
    if job_status:
        db.add(
            PaperCurationJob(
                id=uuid.uuid4(),
                kind="add-evals",
                paper_id=paper.id,
                requested_by="example-admin",
                status=job_status,
                trigger="admin",
                attempt_count=0,
                created_at=datetime.now(UTC),
            )
        )
    db.flush()

    assert _enqueue(db, paper) is False
    assert (
        db.query(PaperCurationWorkflow)
        .filter(PaperCurationWorkflow.policy_version == EXTERNAL_PAPER_POLICY_VERSION)
        .count()
        == 0
    )


def test_completed_enrich_stage_queues_add_evals_in_same_lane(db):
    paper = _paper(db)
    service = CodexPaperJobService()
    enqueue_external_paper_curation(db, paper, settings=SETTINGS, jobs=service)
    db.commit()
    enrich = db.query(PaperCurationJob).one()
    enrich.status = "completed"

    service._advance_workflow(db, enrich, SETTINGS)
    db.commit()

    add_evals = (
        db.query(PaperCurationJob).filter(PaperCurationJob.kind == "add-evals").one()
    )
    assert add_evals.status == "queued"
    assert add_evals.trigger == "admin"
    assert add_evals.policy_version == EXTERNAL_PAPER_POLICY_VERSION
    assert add_evals.priority == 50
    assert add_evals.parent_workflow_id == enrich.parent_workflow_id


def test_late_enrich_completion_closes_workflow_with_finished_evals(db):
    paper = _paper(db)
    service = CodexPaperJobService()
    enqueue_external_paper_curation(db, paper, settings=SETTINGS, jobs=service)
    db.commit()
    enrich = db.query(PaperCurationJob).one()
    workflow = db.get(PaperCurationWorkflow, enrich.parent_workflow_id)
    workflow.status = "running"
    db.add(
        PaperCurationJob(
            id=uuid.uuid4(),
            kind="add-evals",
            paper_id=paper.id,
            requested_by="example-admin",
            status="completed",
            trigger="admin",
            attempt_count=1,
            created_at=datetime.now(UTC),
            parent_workflow_id=workflow.id,
        )
    )
    enrich.status = "completed"
    db.flush()

    service._advance_workflow(db, enrich, SETTINGS)

    assert workflow.status == "completed"


def _ingest(db, monkeypatch, enqueue, *, queue_curation=True):
    monkeypatch.setattr(
        "backend.services.external_resource_service.find_arxiv_paper_for_title",
        lambda *_args: None,
    )
    monkeypatch.setattr(
        "backend.services.external_resource_service.enqueue_external_paper_curation",
        enqueue,
    )
    monkeypatch.setattr(
        "backend.services.external_resource_service.PaperService",
        lambda _db: SimpleNamespace(get_paper_by_id=lambda *_a, **_k: Mock(id=1)),
    )
    service = ExternalResourceService(db)
    monkeypatch.setattr(service, "_link_authors", lambda *_args: (0, 0))
    monkeypatch.setattr(service, "_link_github_repositories", lambda *_args: (0, 0))
    monkeypatch.setattr(
        service,
        "_set_hf_artifacts",
        lambda *_args: {
            "models_added": 0,
            "datasets_added": 0,
            "spaces_added": 0,
            "existing": 0,
        },
    )
    service.add_external_resource(
        ExternalResourceInput(
            source_url="https://huggingface.co/org/new-model",
            title="New Model",
            date_published=date(2026, 10, 16),
        ),
        queue_curation=queue_curation,
    )


def test_ingestion_queues_curation_only_for_newly_created_rows(db, monkeypatch):
    enqueue = Mock(return_value=True)

    _ingest(db, monkeypatch, enqueue)
    _ingest(db, monkeypatch, enqueue)

    enqueue.assert_called_once()
    created = enqueue.call_args.args[1]
    assert created.source == "external"
    assert created.source_url == "https://huggingface.co/org/new-model"


def test_ingestion_can_opt_out_for_callers_with_their_own_workflow(db, monkeypatch):
    enqueue = Mock(return_value=True)

    _ingest(db, monkeypatch, enqueue, queue_curation=False)

    enqueue.assert_not_called()
    assert db.query(Paper).count() == 1


def test_ingestion_archives_the_pdf_only_for_newly_created_rows(db, monkeypatch):
    archive = Mock()
    monkeypatch.setattr(
        "backend.services.external_resource_service.archive_new_external_paper_pdf",
        archive,
    )

    _ingest(db, monkeypatch, Mock(return_value=True))
    _ingest(db, monkeypatch, Mock(return_value=True))

    archive.assert_called_once()
    assert archive.call_args.args == (1, "https://huggingface.co/org/new-model")


def test_ingestion_records_a_pdf_served_from_a_plain_address(db, monkeypatch):
    archive = Mock()
    monkeypatch.setattr(
        "backend.services.external_resource_service.archive_new_external_paper_pdf",
        archive,
    )
    monkeypatch.setattr(
        "backend.services.external_resource_service.served_pdf_url", lambda url: url
    )

    _ingest(db, monkeypatch, Mock(return_value=True))

    url = "https://huggingface.co/org/new-model"
    assert db.query(Paper).one().conference_url_pdf == url
    assert archive.call_args.kwargs["conference_url_pdf"] == url


def test_ingestion_skips_the_probe_when_the_url_cannot_fit_the_pdf_column(
    db, monkeypatch
):
    probe = Mock(side_effect=lambda url: url)
    monkeypatch.setattr(
        "backend.services.external_resource_service.served_pdf_url", probe
    )
    monkeypatch.setattr(
        "backend.services.external_resource_service.archive_new_external_paper_pdf",
        Mock(),
    )
    monkeypatch.setattr(Paper.conference_url_pdf.type, "length", 10)

    _ingest(db, monkeypatch, Mock(return_value=True))

    probe.assert_not_called()
    assert db.query(Paper).one().conference_url_pdf is None


def test_backfill_queues_recent_uncurated_papers_hf_models_first(db):
    from datetime import timedelta

    from backend.services.external_paper_curation_service import (
        backfill_external_paper_curation,
    )

    now = datetime.now(UTC)
    rows = {
        1: (now - timedelta(days=2), None),
        2: (now - timedelta(days=5), ["https://huggingface.co/org/model-2"]),
        3: (now - timedelta(days=1), None),
        4: (now - timedelta(days=45), ["https://huggingface.co/org/model-4"]),
    }
    for number, (created_at, hf_models) in rows.items():
        paper = _paper(db, number=number)
        paper.created_at = created_at
        paper.hf_models = hf_models
    curated = _paper(db, number=5)
    curated.created_at = now
    db.add(
        PaperCurationJob(
            id=uuid.uuid4(),
            kind="enrich-paper",
            paper_id=curated.id,
            requested_by="example-admin",
            status="completed",
            trigger="admin",
            attempt_count=1,
        )
    )
    _paper(db, number=6, source="arxiv").created_at = now
    db.commit()

    preview = backfill_external_paper_curation(
        db, days=30, limit=2, dry_run=True, settings=SETTINGS
    )
    assert preview["eligible"] == 3
    assert preview["eligible_with_hf_models"] == 1
    assert preview["queued_paper_ids"] == [2, 3]
    assert db.query(PaperCurationJob).count() == 1

    result = backfill_external_paper_curation(
        db, days=30, limit=2, settings=SETTINGS, jobs=CodexPaperJobService()
    )
    assert result["queued_paper_ids"] == [2, 3]
    jobs = db.query(PaperCurationJob).filter(PaperCurationJob.paper_id.in_([2, 3]))
    assert {job.requested_by for job in jobs} == {"external-paper-backfill"}
    assert backfill_external_paper_curation(db, days=30, limit=10, settings=SETTINGS)[
        "queued_paper_ids"
    ] == [1]


def test_external_paper_jobs_hold_at_most_two_workers(db, monkeypatch):
    service = CodexPaperJobService()
    for number in range(1, 5):
        enqueue_external_paper_curation(
            db, _paper(db, number=number), settings=SETTINGS, jobs=service
        )
    _paper(db, number=9)
    db.add(
        PaperCurationJob(
            id=uuid.uuid4(),
            kind="add-evals",
            paper_id=9,
            requested_by="example-admin",
            status="queued",
            trigger="admin",
            policy_version="admin-v1",
            priority=0,
            attempt_count=0,
        )
    )
    db.commit()

    def launch(_db, _settings, row):
        row.status = "running"
        _db.commit()

    monkeypatch.setattr(service, "_dispatch_row", launch)
    settings = SimpleNamespace(
        codex_jobs_enabled=True,
        codex_jobs_max_active=4,
        codex_jobs_max_scheduled_active=3,
        codex_curation_scheduler_enabled=False,
    )

    service.dispatch_next(db, settings)

    running = db.query(PaperCurationJob).filter(PaperCurationJob.status == "running")
    assert sorted(job.policy_version for job in running) == [
        "admin-v1",
        EXTERNAL_PAPER_POLICY_VERSION,
        EXTERNAL_PAPER_POLICY_VERSION,
    ]


def test_completed_external_workflow_never_releases_the_daily_canary(db):
    paper = _paper(db)
    service = CodexPaperJobService()
    enqueue_external_paper_curation(db, paper, settings=SETTINGS, jobs=service)
    db.add(PaperCurationSchedulerState(id=1, canary_released=False))
    db.commit()
    job = db.query(PaperCurationJob).one()
    job.kind = "add-evals"
    job.status = "completed"

    service._advance_workflow(db, job, SETTINGS)
    db.commit()

    assert db.query(PaperCurationWorkflow).one().status == "completed"
    assert not db.get(PaperCurationSchedulerState, 1).canary_released


def test_enrich_completion_merges_external_release_before_add_evals(db, monkeypatch):
    paper = _paper(db)
    service = CodexPaperJobService()
    enqueue_external_paper_curation(db, paper, settings=SETTINGS, jobs=service)
    db.commit()
    enrich = db.query(PaperCurationJob).one()
    enrich.status = "completed"
    merged = []
    monkeypatch.setattr(
        "backend.services.curation.job_lifecycle.merge_external_release_duplicate",
        lambda _db, paper_id: merged.append(paper_id) or {"evaluations_moved": 3},
    )

    service._advance_workflow(db, enrich, SETTINGS)

    assert merged == [paper.id]
    assert db.query(PaperCurationJob).filter_by(kind="add-evals").count() == 1


def test_conflicting_release_merge_is_recorded_and_still_queues_add_evals(
    db, monkeypatch
):
    from sqlalchemy.exc import IntegrityError

    paper = _paper(db)
    service = CodexPaperJobService()
    enqueue_external_paper_curation(db, paper, settings=SETTINGS, jobs=service)
    db.commit()
    enrich = db.query(PaperCurationJob).one()
    enrich.status = "completed"

    def fail(*_args):
        raise IntegrityError("INSERT", {}, Exception("duplicate key"))

    monkeypatch.setattr(
        "backend.services.curation.job_lifecycle.merge_external_release_duplicate",
        fail,
    )

    service._advance_workflow(db, enrich, SETTINGS)

    assert db.query(PaperCurationJob).filter_by(kind="add-evals").count() == 1
    workflow = db.get(PaperCurationWorkflow, enrich.parent_workflow_id)
    assert workflow.error == "External release merge failed: duplicate key"

    monkeypatch.setattr(
        "backend.services.curation.job_lifecycle.merge_external_release_duplicate",
        lambda _db, _paper_id: None,
    )
    add_evals = db.query(PaperCurationJob).filter_by(kind="add-evals").one()
    add_evals.status = "completed"
    service._advance_workflow(db, add_evals, SETTINGS)

    assert workflow.status == "completed"
    assert workflow.error is None


def test_unexpected_release_merge_database_errors_propagate(db, monkeypatch):
    from sqlalchemy.exc import OperationalError

    paper = _paper(db)
    service = CodexPaperJobService()
    enqueue_external_paper_curation(db, paper, settings=SETTINGS, jobs=service)
    db.commit()
    enrich = db.query(PaperCurationJob).one()
    enrich.status = "completed"

    def fail(*_args):
        raise OperationalError("SELECT", {}, Exception("boom"))

    monkeypatch.setattr(
        "backend.services.curation.job_lifecycle.merge_external_release_duplicate",
        fail,
    )

    with pytest.raises(OperationalError):
        service._advance_workflow(db, enrich, SETTINGS)


def test_add_evals_completion_retries_skipped_release_merge(db, monkeypatch):
    paper = _paper(db)
    service = CodexPaperJobService()
    enqueue_external_paper_curation(db, paper, settings=SETTINGS, jobs=service)
    db.commit()
    enrich = db.query(PaperCurationJob).one()
    merged = []
    monkeypatch.setattr(
        "backend.services.curation.job_lifecycle.merge_external_release_duplicate",
        lambda _db, paper_id: merged.append(paper_id),
    )
    enrich.status = "completed"
    service._advance_workflow(db, enrich, SETTINGS)
    add_evals = db.query(PaperCurationJob).filter_by(kind="add-evals").one()
    add_evals.status = "completed"

    service._advance_workflow(db, add_evals, SETTINGS)

    assert merged == [paper.id, paper.id]
    assert db.get(PaperCurationWorkflow, add_evals.parent_workflow_id).status == (
        "completed"
    )


def _missing_thumbnail_paper(db, number, *, age_days=5, thumbnail_url=None):
    paper = _paper(db, number=number)
    paper.thumbnail_url = thumbnail_url
    paper.created_at = datetime.now(UTC) - timedelta(days=age_days)
    paper.date_published = date(2026, 1, number)
    db.flush()
    return paper


def _queue_artwork(db, **kwargs):
    return enqueue_missing_thumbnail_artwork(
        db, settings=SETTINGS, jobs=CodexPaperJobService(), **kwargs
    )


def test_artwork_queue_takes_old_enough_external_papers_without_a_thumbnail(db):
    _missing_thumbnail_paper(db, 1)
    _missing_thumbnail_paper(db, 2)
    _missing_thumbnail_paper(db, 3, age_days=0)
    _missing_thumbnail_paper(db, 4, thumbnail_url="/api/thumbnails/custom/x.jpg")
    _paper(db, number=5, source="arxiv").created_at = datetime(2026, 1, 1)
    db.commit()

    result = _queue_artwork(db)

    assert result["queued_paper_ids"] == [2, 1]
    jobs = db.query(PaperCurationJob).all()
    assert {job.kind for job in jobs} == {"enrich-paper"}
    assert {job.policy_version for job in jobs} == {THUMBNAIL_ARTWORK_POLICY_VERSION}
    assert {job.trigger for job in jobs} == {"admin"}
    assert db.query(PaperCurationWorkflow).count() == 0


def test_artwork_queue_honors_the_daily_cap_and_the_cooldown(db):
    for number in range(1, 6):
        _missing_thumbnail_paper(db, number)
    db.commit()

    first = _queue_artwork(db, daily_cap=2)
    second = _queue_artwork(db, daily_cap=2)

    assert first["queued_paper_ids"] == [5, 4]
    assert second["queued"] == 0
    assert second["queued_last_24h"] == 2

    for job in db.query(PaperCurationJob).all():
        job.created_at = datetime.now(UTC) - timedelta(days=2)
        job.status = "completed"
    db.commit()

    third = _queue_artwork(db, daily_cap=2)

    assert third["queued_paper_ids"] == [3, 2]


def test_artwork_queue_skips_papers_with_live_curation_and_dry_runs_write_nothing(db):
    _missing_thumbnail_paper(db, 1)
    paper = _missing_thumbnail_paper(db, 2)
    db.commit()
    _enqueue(db, paper)
    db.commit()
    before = db.query(PaperCurationJob).count()

    result = _queue_artwork(db, dry_run=True)

    assert result["queued_paper_ids"] == [1]
    assert db.query(PaperCurationJob).count() == before
    assert not has_live_thumbnail_artwork_job(db, 1)
    _queue_artwork(db)
    assert has_live_thumbnail_artwork_job(db, 1)


def test_dispatch_runs_one_artwork_job_at_a_time(db, monkeypatch):
    for number in range(1, 4):
        _missing_thumbnail_paper(db, number)
    db.commit()
    service = CodexPaperJobService()
    enqueue_missing_thumbnail_artwork(db, settings=SETTINGS, jobs=service)

    def launch(_db, _settings, row):
        row.status = "running"
        _db.commit()

    monkeypatch.setattr(service, "_dispatch_row", launch)
    service.dispatch_next(
        db,
        SimpleNamespace(
            codex_jobs_enabled=True,
            codex_jobs_max_active=4,
            codex_jobs_max_scheduled_active=3,
            codex_curation_scheduler_enabled=False,
        ),
    )

    statuses = sorted(job.status for job in db.query(PaperCurationJob).all())
    assert statuses == ["queued", "queued", "running"]


def test_trending_artwork_skips_age_and_cap_and_runs_first_in_trending_order(db):
    for number in range(1, 5):
        _missing_thumbnail_paper(db, number)
    _missing_thumbnail_paper(db, 5, age_days=0)
    _missing_thumbnail_paper(db, 6, age_days=0, thumbnail_url="/api/x.jpg")
    _paper(db, number=7, source="arxiv")
    db.commit()
    _queue_artwork(db, daily_cap=2)

    result = enqueue_trending_thumbnail_artwork(
        db, [6, 5, 7, 4, 1], settings=SETTINGS, jobs=CodexPaperJobService()
    )

    assert result["trending_queued_paper_ids"] == [5, 1]
    trending = {
        job.paper_id: job
        for job in db.query(PaperCurationJob).filter(PaperCurationJob.priority == 10)
    }
    assert set(trending) == {5, 1}
    assert trending[5].created_at < trending[1].created_at
    assert {job.policy_version for job in trending.values()} == {
        THUMBNAIL_ARTWORK_POLICY_VERSION
    }
    assert _queue_artwork(db, daily_cap=2)["queued_last_24h"] == 2
    again = enqueue_trending_thumbnail_artwork(
        db, [5, 1], settings=SETTINGS, jobs=CodexPaperJobService()
    )
    assert again["trending_queued"] == 0


def test_trending_artwork_leaves_papers_with_live_curation_to_it(db):
    paper = _missing_thumbnail_paper(db, 1, age_days=0)
    db.commit()
    _enqueue(db, paper)
    db.commit()

    result = enqueue_trending_thumbnail_artwork(
        db, [1], settings=SETTINGS, jobs=CodexPaperJobService()
    )

    assert result["trending_queued"] == 0


def _failed_handoff(db, number, *, source=True, attempts=1, hours_ago=13):
    paper = _missing_thumbnail_paper(db, number)
    _queue_artwork(db)
    job = db.query(PaperCurationJob).filter_by(paper_id=paper.id).one()
    job.status = "failed"
    job.thumbnail_status = "failed"
    job.thumbnail_attempt_count = attempts
    job.thumbnail_finished_at = datetime.now(UTC) - timedelta(hours=hours_ago)
    job.thumbnail_error = "Thumbnail worker failed (SafeOutboundHttpError)"
    if source:
        job.proposal = {
            "enrich": {
                "thumbnail_source": {
                    "kind": "artwork",
                    "url": f"https://example.com/{number}.png",
                    "evidence_url": "https://example.com/",
                }
            }
        }
    db.commit()
    return job


def test_failed_supplied_handoffs_are_requeued_without_a_new_agent_run(db):
    retry = _failed_handoff(db, 1)
    _failed_handoff(db, 2, source=False)
    _failed_handoff(db, 3, attempts=3)
    _failed_handoff(db, 4, hours_ago=1)
    published = _failed_handoff(db, 5)
    db.get(Paper, published.paper_id).thumbnail_url = "/api/thumbnails/custom/x.jpg"
    db.commit()
    jobs_before = db.query(PaperCurationJob).count()

    dry = retry_failed_thumbnail_handoffs(db, dry_run=True)
    assert dry["handoffs_requeued_paper_ids"] == [1]
    assert retry.thumbnail_status == "failed"

    result = retry_failed_thumbnail_handoffs(db)

    assert result["handoffs_requeued_paper_ids"] == [1]
    assert retry.thumbnail_status == "queued"
    assert retry.thumbnail_attempt_count == 1
    assert retry.thumbnail_error is None
    assert has_live_thumbnail_artwork_job(db, 1)
    assert db.query(PaperCurationJob).count() == jobs_before
