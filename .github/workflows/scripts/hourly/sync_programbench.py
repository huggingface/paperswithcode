"""Refresh paper-linked evaluations from the living ProgramBench leaderboard."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_programbench", __doc__))
