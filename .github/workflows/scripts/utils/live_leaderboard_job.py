"""Shared CRON job for boards on the shared live leaderboard engine."""

import argparse

import httpx

from backend.database.connection import db_manager
from backend.services.carbon_board_syncs import BOARD_SYNCS
from backend.services.live_leaderboard_sync import (
    LeaderboardEntry,
    LiveLeaderboard,
    LiveLeaderboardSyncService,
)
from scripts.utils.cron_helpers import CronJobBase


class LiveLeaderboardJob(CronJobBase):
    def __init__(self, job_name: str, *, dry_run: bool = False):
        super().__init__(job_name=job_name, log_level="INFO")
        self.dry_run = dry_run

    def fetch(self) -> list[tuple[LiveLeaderboard, list[LeaderboardEntry]]]:
        """Return each board this job publishes with its upstream entries."""
        sync = BOARD_SYNCS[self.job_name]
        try:
            return sync.published(None)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in sync.skip_statuses:
                raise
            self.logger.warning(
                "%s_upstream_unavailable status=%s; existing rows are kept",
                self.job_name,
                exc.response.status_code,
            )
            return []

    def run(self):
        boards = self.fetch()
        if not boards:
            return
        session = db_manager.session_local()
        processed = 0
        try:
            for board, entries in boards:
                stats = LiveLeaderboardSyncService(session, board).sync(
                    entries, commit=not self.dry_run
                )
                self.logger.info(
                    "%s %s %s %s",
                    self.job_name,
                    board.dataset_slug,
                    board.metric,
                    stats.to_dict(),
                )
                processed += stats.matched
                # Scheduled jobs never create papers: unreviewed models become
                # release-radar signals, and missing papers wait for a reviewer.
                for name, values in (
                    ("unreviewed", stats.unreviewed),
                    ("missing_papers", stats.missing_papers),
                    ("not_paper_backed", stats.not_paper_backed),
                    ("missing_upstream", stats.missing_upstream),
                    ("deleted", stats.deleted),
                ):
                    if values:
                        self.logger.warning(
                            "%s_%s models=%s", self.job_name, name, "|".join(values)
                        )
            self.logger.info("Papers processed: %s", processed)
        finally:
            session.close()


def main(job_name: str, description: str, job_class=LiveLeaderboardJob) -> int:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    return 0 if job_class(job_name, dry_run=args.dry_run).execute() else 1
