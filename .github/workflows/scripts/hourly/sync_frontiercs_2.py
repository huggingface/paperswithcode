"""Refresh reviewed FrontierCS 2 evaluations from frontier-cs.org."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_frontiercs_2", __doc__))
