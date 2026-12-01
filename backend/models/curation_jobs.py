"""API models for paper curation jobs."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

JobKind = Literal[
    "add-evals",
    "enrich-paper",
    "resolve-model-paper",
    "review-benchmark-gaps",
    "add-benchmark",
]


JobStatus = Literal[
    "queued",
    "dispatching",
    "running",
    "completed",
    "failed",
    "canceled",
    "awaiting_markdown",
]


class CodexPaperJob(BaseModel):
    id: uuid.UUID
    paper_id: int | None
    candidate_id: uuid.UUID | None = None
    benchmark_candidate_id: uuid.UUID | None = None
    release_signal_id: uuid.UUID | None = None
    paper_route: str | None
    paper_title: str | None
    requested_by: str
    kind: JobKind
    status: JobStatus
    hf_job_id: str | None = None
    hf_job_url: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    submitted_at: datetime | None = None
    applied_at: datetime | None = None
    report: str | None = None
    error: str | None = None
    attempt_count: int
    thumbnail: dict | None = None
    parent_workflow_id: uuid.UUID | None = None
    trigger: str = "admin"
    cohort_date: date | None = None
    policy_version: str = "admin-v1"
    priority: int = 100
    repository_sha: str | None = None
    skill_sha256: str | None = None
    prompt_sha256: str | None = None
    model: str | None = None
    reasoning_effort: str | None = None
    codex_cli_version: str | None = None
    trace_status: str = "pending"
    trace_uri: str | None = None
    trace_sha256: str | None = None
    trace_files_url: str | None = None
    agent_trace_url: str | None = None
    proposal: dict | None = None
    validation_summary: dict | None = None
    mutation_result: dict | None = None
    url_candidates: dict | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    duration_ms: int | None = None
    audit_status: str = "unreviewed"
    runner: str = "codex"
    paired_job_id: uuid.UUID | None = None
    pair_diff: dict | None = None


class CodexPaperJobCounts(BaseModel):
    total: int = 0
    queued: int = 0
    dispatching: int = 0
    running: int = 0
    completed: int = 0
    failed: int = 0
    canceled: int = 0
    awaiting_markdown: int = 0


class CodexPaperJobsResponse(BaseModel):
    timestamp: datetime
    jobs: list[CodexPaperJob]
    summary: CodexPaperJobCounts
    workflows: list[dict] = Field(default_factory=list)
    benchmark_candidates: list[dict] = Field(default_factory=list)
    scheduler: dict = Field(default_factory=dict)


class PaperCurationHistoryResponse(BaseModel):
    """Every curation job that touched one paper, newest first, for admins."""

    paper_id: int
    jobs: list[CodexPaperJob]
    scheduler_pause: dict | None = None
