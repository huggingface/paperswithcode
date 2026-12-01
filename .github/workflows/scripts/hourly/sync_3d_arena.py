"""Refresh 3D Arena evaluations from its living image-to-3D leaderboard."""

from scripts.utils.live_leaderboard_job import main

if __name__ == "__main__":
    raise SystemExit(main("sync_3d_arena", __doc__))
