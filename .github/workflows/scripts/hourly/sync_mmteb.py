"""Refresh the arXiv-backed MMTEB v2 overall leaderboard."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_mmteb", __doc__, lanes=("overall",)))
