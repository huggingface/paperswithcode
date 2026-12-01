"""Refresh TabArena evaluations from its living tabular model leaderboard."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_tabarena", __doc__))
