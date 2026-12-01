"""Refresh ParseBench-2 evaluations from its leaderboard-v2.csv."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_parsebench_2", __doc__))
