"""Refresh paper-linked evaluations from the three ARC Prize leaderboards."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_arc_prize", __doc__))
