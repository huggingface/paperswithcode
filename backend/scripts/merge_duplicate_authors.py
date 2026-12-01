"""Merge duplicate author rows that provably name the same person (daily CRON).

See ``backend/services/author_dedup_service.py`` for the evidence rules. Each
merge is committed on its own and logged as one JSON line with the moved
links, so any merge can be reversed from the log. Merges whose papers could
not be checked on Hugging Face within ``--max-hf-requests`` wait for the next
run.

    python -m backend.scripts.merge_duplicate_authors --dry-run
    python -m backend.scripts.merge_duplicate_authors --limit 100
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from backend.database.connection import db_manager
from backend.services.author_dedup_service import (
    HfPaperAuthors,
    MergeConflict,
    apply_merge,
    arxiv_ids_by_author,
    load_inputs,
    plan_checked_merges,
)

JOB_NAME = "merge_duplicate_authors"
logger = logging.getLogger(JOB_NAME)


def add_cron_log_file() -> None:
    log_dir = os.environ.get("PWC_CRON_LOG_DIR")
    if not log_dir:
        return
    path = Path(log_dir)
    path.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(
        path / f"{JOB_NAME}_{datetime.now(timezone.utc):%Y%m%d}.log"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    )
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Plan and check only")
    parser.add_argument("--limit", type=int, default=2000, help="Most merges per run")
    parser.add_argument(
        "--max-hf-requests",
        type=int,
        default=1500,
        help="Hugging Face paper lookups per run",
    )
    return parser.parse_args()


def run_logged(args: argparse.Namespace) -> str:
    started = datetime.now(timezone.utc)
    logger.info("Starting cron job: %s", JOB_NAME)
    logger.info("Start time: %s", started.isoformat())
    try:
        summary = merge_authors(args)
    except Exception as error:
        logger.error("Cron job failed: %s", JOB_NAME)
        logger.error("Error: %s", error)
        raise
    finished = datetime.now(timezone.utc)
    logger.info("Cron job completed successfully: %s", JOB_NAME)
    logger.info("End time: %s", finished.isoformat())
    logger.info("Duration: %.2f seconds", (finished - started).total_seconds())
    return summary


def merge_authors(args: argparse.Namespace) -> str:
    hf = HfPaperAuthors(max_requests=args.max_hf_requests)
    with db_manager.session_local() as db:
        inputs = load_inputs(db)
        arxiv_ids: dict[int, set[str]] = {}

        def source_papers(author_id: int) -> set[str]:
            if author_id not in arxiv_ids:
                arxiv_ids.update(arxiv_ids_by_author(db, [author_id]))
            return arxiv_ids[author_id]

        merges, stats = plan_checked_merges(inputs, source_papers, hf, args.limit)
        for source in sorted(inputs.vetoed):
            logger.info("veto %s", json.dumps({"author_id": source}))
        for merge in merges:
            if args.dry_run:
                stats["would_merge"] += 1
                continue
            try:
                change = apply_merge(db, merge)
            except MergeConflict as error:
                db.rollback()
                stats["skip_two_people_on_one_paper"] += 1
                logger.info("conflict %s", error)
                continue
            db.commit()
            stats["merged"] += 1
            logger.info("merge %s", json.dumps(change, default=str))
    summary = json.dumps({"dry_run": args.dry_run, **stats}, sort_keys=True)
    logger.info("summary %s", summary)
    return summary


def main() -> int:
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    add_cron_log_file()
    print(run_logged(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
