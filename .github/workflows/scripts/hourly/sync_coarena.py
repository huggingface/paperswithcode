"""Refresh CoArena evaluations from its living computer-use agent leaderboard."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_coarena", __doc__))
