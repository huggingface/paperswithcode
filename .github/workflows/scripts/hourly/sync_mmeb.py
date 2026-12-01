"""Refresh one linked MMEB-v2/v3 overall leaderboard."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_mmeb", __doc__, lanes=("v2", "v3")))
