"""Refresh RSI-Inference Bench evaluations from the official leaderboard."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_rsi_inference", __doc__))
