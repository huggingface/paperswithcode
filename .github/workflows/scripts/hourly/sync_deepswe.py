"""Refresh DeepSWE evaluations from its living v1.1 leaderboard."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_deepswe", __doc__))
