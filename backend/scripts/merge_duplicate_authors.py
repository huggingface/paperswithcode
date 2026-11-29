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
from collections import Counter

from backend.database.connection import db_manager
from backend.services.author_dedup_service import (
    HfBudgetExhausted,
    HfPaperAuthors,
    MergeConflict,
    apply_merge,
    claimed_by_other_account,
    load_inputs,
    plan_merges,
    source_arxiv_ids,
)

logger = logging.getLogger("merge_duplicate_authors")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Plan and check only")
    parser.add_argument("--limit", type=int, default=2000, help="Most merges per run")
    parser.add_argument(
        "--max-hf-requests",
        type=int,
        default=1500,
        help="Hugging Face paper lookups per run",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    stats: Counter[str] = Counter()
    hf = HfPaperAuthors(max_requests=args.max_hf_requests)
    with db_manager.session_local() as db:
        merges = plan_merges(load_inputs(db), stats)[: args.limit]
        arxiv_ids = source_arxiv_ids(db, merges) if merges else {}
        for merge in merges:
            try:
                vetoed = claimed_by_other_account(merge, arxiv_ids[merge.source.id], hf)
            except HfBudgetExhausted:
                stats["deferred_hf_budget"] += len(merges) - stats["checked"]
                break
            stats["checked"] += 1
            if vetoed:
                stats["vetoed_claimed_by_other_account"] += 1
                logger.info(
                    "veto %s",
                    json.dumps(
                        {
                            "author_id": merge.source.id,
                            "into_author_id": merge.target.id,
                        }
                    ),
                )
                continue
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
    print(json.dumps({"dry_run": args.dry_run, **stats}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
