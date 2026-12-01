"""Refresh Cognition FrontierCode 2.0 evaluations from its live leaderboard."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_frontiercode", __doc__))
