"""Production entrypoint for rolling HF daily-paper curation reconciliation."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from backend.config import get_settings
from backend.database.connection import get_database_session
from backend.services.curation.job_policy import CanaryDispatchFailed
from backend.models.database import PaperCurationJob
from backend.services.curation.traces import CurationTraceService
from backend.services.external_paper_curation_service import (
    THUMBNAIL_ARTWORK_DAILY_CAP,
    backfill_external_paper_curation,
    enqueue_missing_thumbnail_artwork,
    enqueue_trending_thumbnail_artwork,
    retry_failed_thumbnail_handoffs,
)
from backend.services.hf_daily_curation_service import (
    CurationRetryConflict,
    HFDailyCurationService,
)
from backend.services.papers.service import PaperService
from backend.services.papers.trending_rank import trending_week_window

JOB_NAME = "enqueue_hf_daily_paper_curation"
TRENDING_ARTWORK_TOP = 50
PROCESSED_KEYS = (
    "created",
    "retried",
    "released_deferred",
    "released_markdown_ready",
    "released_admin_markdown_ready",
)


def trending_paper_ids(db) -> list[int]:
    papers = PaperService(db)
    week_start, week_end = trending_week_window(datetime.now(timezone.utc).date())
    this_week = papers.trending_paper_ids(
        TRENDING_ARTWORK_TOP, published_after=week_start, published_before=week_end
    )
    return list(
        dict.fromkeys(this_week + papers.trending_paper_ids(TRENDING_ARTWORK_TOP))
    )


def cron_logger() -> logging.Logger | None:
    log_dir = os.environ.get("PWC_CRON_LOG_DIR")
    if not log_dir:
        return None
    path = Path(log_dir)
    path.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(
        path / f"{JOB_NAME}_{datetime.now(timezone.utc):%Y%m%d}.log"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    )
    logger = logging.getLogger(f"cron.{JOB_NAME}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for existing in logger.handlers[:]:
        logger.removeHandler(existing)
        existing.close()
    logger.addHandler(handler)
    return logger


def reconcile_with_cron_log(service: HFDailyCurationService, db, args) -> dict:
    logger = cron_logger()
    if logger is None:
        return run_reconcile(service, db, args)
    logger.info("Starting cron job: %s", JOB_NAME)
    try:
        result = run_reconcile(service, db, args)
    except Exception as error:
        logger.error("Cron job failed: %s", JOB_NAME)
        logger.error("Error: %s", error)
        raise
    logger.info(
        "Papers processed: %d", sum(int(result.get(key) or 0) for key in PROCESSED_KEYS)
    )
    logger.info("Cron job completed successfully: %s", JOB_NAME)
    return result


def run_reconcile(service: HFDailyCurationService, db, args) -> dict:
    if not args.dry_run:
        service.job_service.reconcile(db, service.settings)
    return service.reconcile(
        today=args.date,
        lookback_days=args.lookback_days,
        paper_limit=args.limit,
        dry_run=args.dry_run,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", type=date.fromisoformat)
    parser.add_argument("--lookback-days", type=int, default=7, choices=range(1, 31))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--dry-run", action="store_true")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--enable-dispatch", action="store_true")
    action.add_argument("--disable-dispatch", action="store_true")
    action.add_argument("--canary-job", type=uuid.UUID)
    action.add_argument("--retry-job", type=uuid.UUID)
    action.add_argument("--retry-trace", type=uuid.UUID)
    action.add_argument("--reconcile-jobs", action="store_true")
    action.add_argument("--validate-job", type=uuid.UUID)
    action.add_argument("--status", action="store_true")
    action.add_argument(
        "--backfill-external-days",
        type=int,
        choices=range(1, 91),
        metavar="DAYS",
        help="queue curation for external papers created in the last DAYS "
        "days that never had a curation job (bounded by --limit, default 20)",
    )
    action.add_argument(
        "--queue-thumbnail-artwork",
        action="store_true",
        help="queue top-trending external papers without a thumbnail to an "
        "artwork agent first, then the backlog (at most --limit per 24 hours, "
        f"default {THUMBNAIL_ARTWORK_DAILY_CAP})",
    )
    parser.add_argument("--reason")
    args = parser.parse_args()
    session = get_database_session()
    db = next(session)
    try:
        service = HFDailyCurationService(db, get_settings())
        if args.status:
            result = service.status()
        elif args.backfill_external_days:
            result = backfill_external_paper_curation(
                db,
                days=args.backfill_external_days,
                limit=args.limit or 20,
                dry_run=args.dry_run,
                settings=service.settings,
            )
            if not args.dry_run:
                service.job_service.dispatch_next(db, service.settings)
        elif args.queue_thumbnail_artwork:
            result = enqueue_trending_thumbnail_artwork(
                db,
                trending_paper_ids(db),
                dry_run=args.dry_run,
                settings=service.settings,
            )
            result |= retry_failed_thumbnail_handoffs(db, dry_run=args.dry_run)
            result |= enqueue_missing_thumbnail_artwork(
                db,
                daily_cap=args.limit or THUMBNAIL_ARTWORK_DAILY_CAP,
                dry_run=args.dry_run,
                settings=service.settings,
            )
            if not args.dry_run:
                service.job_service.dispatch_next(db, service.settings)
        elif args.retry_trace:
            row = db.get(PaperCurationJob, args.retry_trace)
            if row is None or row.trace_status != "finalize_failed":
                raise ValueError("Job is not awaiting trace finalization")
            result = CurationTraceService(db, service.settings).retry_finalize(row)
        elif args.reconcile_jobs:
            service.job_service.reconcile(db, service.settings)
            result = service.status()
        elif args.canary_job:
            try:
                result = service.dispatch_canary_job(args.canary_job)
            except CanaryDispatchFailed as error:
                result = {
                    "error": str(error),
                    "job_id": str(args.canary_job),
                    "launched": False,
                }
        elif args.retry_job:
            try:
                result = service.retry_scheduled_job(args.retry_job)
            except CurationRetryConflict as error:
                result = {
                    "error": str(error),
                    "job_id": str(args.retry_job),
                    "retry_conflict": True,
                }
        elif args.validate_job:
            result = service.validator_replay(args.validate_job)
        elif args.enable_dispatch:
            result = service.set_dispatch(True)
        elif args.disable_dispatch:
            result = service.set_dispatch(False, reason=args.reason)
        elif args.dry_run:
            result = run_reconcile(service, db, args)
        else:
            result = reconcile_with_cron_log(service, db, args)
        summary = json.dumps(result, default=str, sort_keys=True)
        print(f"HF_DAILY_CURATION_SUMMARY {summary}", file=sys.stderr)
        print(summary)
        return (
            1
            if result.get("valid") is False
            or result.get("launched") is False
            or result.get("retry_conflict") is True
            else 0
        )
    finally:
        try:
            next(session)
        except StopIteration:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
