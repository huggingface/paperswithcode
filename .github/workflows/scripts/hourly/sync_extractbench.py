"""Refresh ExtractBench evaluations from its leaderboard.csv."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_extractbench", __doc__))
