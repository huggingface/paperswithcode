"""Refresh TALENT, MulTaBench and STRABLE evaluations from their leaderboards."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_tabular_benchmarks", __doc__))
