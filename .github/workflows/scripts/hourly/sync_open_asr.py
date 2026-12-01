"""Refresh paper-linked evaluations from the living Open ASR Leaderboard."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_open_asr", __doc__))
