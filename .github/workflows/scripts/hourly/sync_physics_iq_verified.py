"""Refresh reviewed Physics-IQ Verified evaluations from the official README."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_physics_iq_verified", __doc__))
