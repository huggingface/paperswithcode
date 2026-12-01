"""Refresh paper-linked Artificial Analysis language, TTS, and Decision Index evaluations."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_artificial_analysis", __doc__))
