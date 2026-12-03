"""Curator runner selection, release revision and the bootstrap bundle."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from huggingface_hub.errors import HfHubHTTPError
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.models.curation_jobs import (
    JobKind,
)
from backend.models.database import (
    PaperCurationBootstrapBundle,
    PaperCurationJob,
)
from backend.services.curation.job_policy import (
    CURATOR_BOOTSTRAP_PATHS,
    PI_LIVE_TRIGGER,
    PI_SHADOW_TRIGGER,
)
from backend.utils.time import utc_now


def _curator_skill_digest(kind: JobKind) -> str:
    root = Path(__file__).parents[3]
    skill_name = (
        "resolve-model-paper"
        if kind == "resolve-model-paper"
        else "enrich-paper"
        if kind == "enrich-paper"
        else "add-evals"
    )
    paths = [
        root / ".agents/skills/remote-paper-curation/SKILL.md",
        root / f".agents/skills/{skill_name}/SKILL.md",
    ]
    return hashlib.sha256(b"\0".join(path.read_bytes() for path in paths)).hexdigest()


def _curator_bootstrap_bundle(revision: str) -> dict:
    root = Path(__file__).parents[3]
    files = []
    for relative in CURATOR_BOOTSTRAP_PATHS:
        content = (root / relative).read_bytes()
        files.append(
            {
                "path": relative,
                "sha256": hashlib.sha256(content).hexdigest(),
                "content_b64": base64.b64encode(content).decode(),
            }
        )
    return {"revision": revision, "files": files}


def _bootstrap_bundle_key(bundle: dict) -> str:
    canonical = json.dumps(bundle, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _store_bootstrap_bundle(db: Session, revision: str) -> str | None:
    """Store the release's bootstrap snapshot once and return its content key."""
    if len(revision) != 40:
        return None
    bundle = _curator_bootstrap_bundle(revision)
    key = _bootstrap_bundle_key(bundle)
    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            pg_insert(PaperCurationBootstrapBundle)
            .values(sha256=key, bundle=bundle)
            .on_conflict_do_nothing()
        )
    elif db.get(PaperCurationBootstrapBundle, key) is None:
        db.add(PaperCurationBootstrapBundle(sha256=key, bundle=bundle))
        db.flush()
    return key


def _persisted_bootstrap_bundle(row: PaperCurationJob) -> dict | None:
    if row.bootstrap_bundle_sha256 is None:
        return None
    bundle = row.stored_bootstrap_bundle.bundle
    if _bootstrap_bundle_key(bundle) != row.bootstrap_bundle_sha256:
        raise ValueError("Persisted bootstrap bundle does not match its key")
    return bundle


def _validated_bootstrap_bundle(row: PaperCurationJob, bundle: dict) -> dict:
    if not isinstance(bundle, dict) or bundle.get("revision") != row.repository_sha:
        raise ValueError("Persisted bootstrap revision does not match the job")
    files = bundle.get("files")
    if not isinstance(files, list) or len(files) != len(CURATOR_BOOTSTRAP_PATHS):
        raise ValueError("Persisted bootstrap file allowlist is incomplete")
    if {item.get("path") for item in files if isinstance(item, dict)} != set(
        CURATOR_BOOTSTRAP_PATHS
    ):
        raise ValueError("Persisted bootstrap file allowlist is incomplete")
    for item in files:
        try:
            content = base64.b64decode(item["content_b64"], validate=True)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Persisted bootstrap content is invalid") from exc
        if hashlib.sha256(content).hexdigest() != item.get("sha256"):
            raise ValueError("Persisted bootstrap hash mismatch")
    return bundle


def _launch_error(exc: Exception) -> str:
    """Keep the useful Hub response without leaking request credentials."""
    if isinstance(exc, HfHubHTTPError):
        detail = getattr(exc, "server_message", None) or str(exc)
        detail = " ".join(detail.split())
        return f"Could not launch Hugging Face Job: {detail[:1_000]}"
    return f"Could not launch Hugging Face Job ({type(exc).__name__})."


def _release_git_revision(root: Path) -> str | None:
    try:
        manifest = json.loads((root / "release.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    revision = manifest.get("git_sha")
    return revision if isinstance(revision, str) and len(revision) == 40 else None


def _runner_fields(settings: Settings, runner: str, kind: str) -> dict[str, str]:
    """Model, effort, and harness version recorded on a job of each runner."""
    if runner == "pi":
        thinking = (
            settings.curation_pi_enrich_thinking
            if kind == "enrich-paper"
            else settings.curation_pi_thinking
        )
        return {
            "model": settings.curation_pi_model,
            "reasoning_effort": thinking,
            "codex_cli_version": f"pi@{settings.curation_pi_cli_version}",
        }
    return {
        "model": settings.codex_jobs_model,
        "reasoning_effort": settings.codex_jobs_reasoning_effort,
        "codex_cli_version": settings.codex_jobs_cli_version,
    }


def is_pi_shadow(row: PaperCurationJob) -> bool:
    return row.trigger == PI_SHADOW_TRIGGER


def live_runner(settings: Settings, row: PaperCurationJob) -> str:
    """Runner that applies a non-shadow job; Pi has replaced Codex for daily enrich."""
    if (
        settings.curation_enrich_runner == "pi"
        and row.kind == "enrich-paper"
        and row.trigger == PI_LIVE_TRIGGER
    ):
        return "pi"
    return "codex"


def daily_runner_outcomes(db: Session, since: datetime) -> list[dict]:
    """Finished daily-curation jobs per runner and stage, shadow jobs excluded."""
    outcomes: dict[tuple[str, str], dict] = {}
    for runner, kind, status, count in (
        db.query(
            PaperCurationJob.runner,
            PaperCurationJob.kind,
            PaperCurationJob.status,
            func.count(PaperCurationJob.id),
        )
        .filter(
            PaperCurationJob.trigger == PI_LIVE_TRIGGER,
            PaperCurationJob.created_at >= since,
            PaperCurationJob.status.in_(("completed", "failed")),
        )
        .group_by(
            PaperCurationJob.runner, PaperCurationJob.kind, PaperCurationJob.status
        )
        .all()
    ):
        entry = outcomes.setdefault(
            (runner, kind),
            {"runner": runner, "kind": kind, "completed": 0, "failed": 0},
        )
        entry[status] = int(count)
    return [outcomes[key] for key in sorted(outcomes)]


def runner_summary(db: Session, settings: Settings) -> dict:
    """Which runner does daily curation, how each fared this week, and Pi shadow state."""
    since = utc_now() - timedelta(days=7)
    shadow = dict(
        db.query(PaperCurationJob.status, func.count(PaperCurationJob.id))
        .filter(
            PaperCurationJob.trigger == PI_SHADOW_TRIGGER,
            PaperCurationJob.runner == "pi",
            PaperCurationJob.created_at >= since,
        )
        .group_by(PaperCurationJob.status)
        .all()
    )
    unjudged = (
        db.query(func.count(PaperCurationJob.id))
        .filter(
            PaperCurationJob.trigger == PI_SHADOW_TRIGGER,
            PaperCurationJob.runner == "pi",
            PaperCurationJob.pair_diff.isnot(None),
            PaperCurationJob.pair_judgment.is_(None),
        )
        .scalar()
    )
    return {
        "enrich_runner": settings.curation_enrich_runner,
        "codex_model": settings.codex_jobs_model,
        "pi_model": settings.curation_pi_model,
        "daily_last_7_days": daily_runner_outcomes(db, since),
        "shadow": {
            "sample_rate": settings.curation_pi_shadow_sample_rate,
            "completed_last_7_days": int(shadow.get("completed", 0)),
            "failed_last_7_days": int(shadow.get("failed", 0)),
            "pairs_unjudged": int(unjudged or 0),
        },
    }


def _git_revision() -> str:
    configured_revision = os.getenv("PWC_CODEX_JOBS_GIT_SHA", "").strip()
    if configured_revision:
        return configured_revision
    root = Path(__file__).parents[3]
    release_revision = _release_git_revision(root)
    if release_revision:
        return release_revision
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, cwd=root
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "HEAD"
