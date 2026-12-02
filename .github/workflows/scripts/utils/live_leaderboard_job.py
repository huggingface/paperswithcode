"""Shared CRON job for boards on the shared live leaderboard engine."""

import argparse

import httpx

from backend.database.connection import db_manager
from backend.services.leaderboard_sync.boards import BOARD_SYNCS
from backend.services.leaderboard_sync.engine import (
    LeaderboardEntry,
    LiveLeaderboard,
    LiveLeaderboardSyncService,
)
from scripts.utils.cron_helpers import CronJobBase


class LiveLeaderboardJob(CronJobBase):
    def __init__(self, job_name: str, *, dry_run: bool = False):
        super().__init__(job_name=job_name, log_level="INFO")
        self.dry_run = dry_run

    def fetch(self, feed) -> list[tuple[LiveLeaderboard, list[LeaderboardEntry]]]:
        """Return each board a feed publishes with its upstream entries."""
        try:
            return feed(None)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in BOARD_SYNCS[self.job_name].skip_statuses:
                raise
            self.logger.warning(
                "%s_upstream_unavailable status=%s; existing rows are kept",
                self.job_name,
                exc.response.status_code,
            )
            return []

    def run(self):
        """Fetch each feed before touching the database, and open a session
        only once a feed has boards to publish."""
        session = None
        processed = 0
        try:
            for feed in BOARD_SYNCS[self.job_name].feeds:
                boards = self.fetch(feed)
                if boards and session is None:
                    session = db_manager.session_local()
                for board, entries in boards:
                    processed += self.publish(session, board, entries)
            if session is not None:
                self.logger.info("Papers processed: %s", processed)
        finally:
            if session is not None:
                session.close()

    def publish(self, session, board: LiveLeaderboard, entries) -> int:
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
        return stats.matched


def main(
    job_name: str,
    description: str,
    job_class=LiveLeaderboardJob,
    *,
    lanes: tuple[str, ...] = (),
) -> int:
    """Run one job; a script serving several jobs takes the lane as its
    argument and runs ``<job_name>_<lane>``."""
    parser = argparse.ArgumentParser(description=description)
    if lanes:
        parser.add_argument("lane", choices=lanes)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    name = f"{job_name}_{args.lane}" if lanes else job_name
    return 0 if job_class(name, dry_run=args.dry_run).execute() else 1
