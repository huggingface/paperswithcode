"""Leaderboard sync jobs: hourly imports of external leaderboards."""

from __future__ import annotations

from typing import Any

from backend.services.cron.job_model import CronJobDefinition, SchedulePolicy


def _sync(
    job_id: str, display_name: str, minute: int, **overrides: Any
) -> CronJobDefinition:
    fields: dict[str, Any] = {
        "id": job_id,
        "display_name": display_name,
        "category": "hourly",
        "schedule": f"{minute} * * * * (hourly)",
        "script_path": f"hourly/{job_id}.py",
        "process_patterns": (f"scripts.hourly.{job_id}",),
        "expected_runtime_minutes": 5,
        "stale_after_minutes": 150,
        "critical": False,
        "healthy_no_work_allowed": False,
        "output_evaluator": "generic",
        "dashboard_group": "leaderboard_sync",
        "schedule_policies": (SchedulePolicy.fixed(60, offset_minutes=minute),),
    }
    return CronJobDefinition(**(fields | overrides))


def _two_hourly_sync(
    job_id: str, display_name: str, schedule: str, offset_minutes: int, **overrides: Any
) -> CronJobDefinition:
    return _sync(
        job_id,
        display_name,
        offset_minutes % 60,
        schedule=schedule,
        schedule_policies=(SchedulePolicy.fixed(120, offset_minutes=offset_minutes),),
        stale_after_minutes=270,
        **overrides,
    )


LEADERBOARD_SYNC_JOBS: tuple[CronJobDefinition, ...] = (
    _sync("sync_3d_arena", "Sync 3D Arena", 5),
    _sync("sync_tabarena", "Sync TabArena", 55, output_evaluator="tabarena"),
    _sync("sync_open_asr", "Sync Open ASR Leaderboard", 15),
    _sync("sync_open_tts", "Sync Open TTS Leaderboards", 18),
    _sync(
        "sync_mmteb_overall",
        "Sync MMTEB v2 Overall",
        7,
        script_path="hourly/sync_mmteb.py",
        process_patterns=("scripts.hourly.sync_mmteb overall",),
    ),
    _sync(
        "sync_mmeb_v2",
        "Sync MMEB-v2 Overall",
        12,
        script_path="hourly/sync_mmeb.py",
        process_patterns=("scripts.hourly.sync_mmeb v2",),
    ),
    _sync(
        "sync_mmeb_v3",
        "Sync MMEB-v3 Overall",
        42,
        script_path="hourly/sync_mmeb.py",
        process_patterns=("scripts.hourly.sync_mmeb v3",),
    ),
    _sync("sync_deepswe", "Sync DeepSWE Leaderboard", 25),
    _two_hourly_sync(
        "sync_artificial_analysis",
        "Sync Artificial Analysis Leaderboards",
        "35 */2 * * * (every two hours)",
        35,
        output_evaluator="artificial_analysis",
    ),
    _sync("sync_programbench", "Sync ProgramBench Leaderboard", 40),
    _sync("sync_parsebench", "Sync ParseBench Leaderboard", 20),
    _sync("sync_parsebench_2", "Sync ParseBench-2 Leaderboard", 24),
    _sync("sync_extractbench", "Sync ExtractBench Leaderboard", 32),
    _sync("sync_physics_iq_verified", "Sync Physics-IQ Verified Leaderboard", 28),
    _sync("sync_vals_finance_agent", "Sync Vals AI Finance Agent v2 Leaderboard", 47),
    _sync("sync_surge_chartography", "Sync Surge AI Chartography Leaderboard", 38),
    _sync("sync_swe_marathon", "Sync SWE-Marathon Leaderboard (Abundant AI)", 26),
    _sync("sync_jevbench", "Sync JevBench Leaderboard (Benchmark Heaven)", 37),
    _sync("sync_sle", "Sync Science's Last Exam Leaderboards", 41),
    _sync("sync_hfe", "Sync HFE Leaderboard", 57),
    _sync("sync_rsi_exam", "Sync RSI-Exam Leaderboard", 49),
    _sync("sync_frontier_rsi", "Sync FrontierRSI Leaderboard", 19),
    _sync("sync_rsi_inference", "Sync RSI-Inference Bench Leaderboards", 29),
    _sync("sync_rsi_infra", "Sync RSI-Infra Bench Leaderboard", 44),
    _sync("sync_frontiercs_2", "Sync FrontierCS 2 Leaderboard", 43),
    _sync("sync_vals_index", "Sync Vals Index Leaderboard", 3),
    _sync("sync_swe_sweep", "Sync SWE-sweep Leaderboard", 8),
    _sync("sync_vending_bench_2", "Sync Vending-Bench 2 Leaderboard", 13),
    _sync("sync_blueprint_bench_2", "Sync Blueprint-Bench 2 Leaderboard", 16),
    _sync("sync_riemann_bench", "Sync Riemann-Bench Leaderboard", 23),
    _sync("sync_cwe_bench", "Sync CWE-bench Leaderboard", 34),
    _sync("sync_exploitgym", "Sync ExploitGym Leaderboard", 46),
    _sync("sync_cybergym", "Sync CyberGym Leaderboard", 9),
    _sync("sync_patcheval_verified", "Sync PatchEval-Verified Leaderboard", 21),
    _two_hourly_sync(
        "sync_critpt",
        "Sync CritPt Leaderboard (Artificial Analysis)",
        "52 */2 * * * (every two hours)",
        52,
    ),
    _two_hourly_sync(
        "sync_critpt_v2",
        "Sync CritPt v2 Leaderboard (Artificial Analysis)",
        "52 1-23/2 * * * (every two hours)",
        112,
    ),
    _two_hourly_sync(
        "sync_terminal_bench_science",
        "Sync Terminal-Bench-Science Leaderboard (Artificial Analysis)",
        "54 */2 * * * (every two hours)",
        54,
    ),
    _sync("sync_frontiercode", "Sync FrontierCode Leaderboard", 45),
    _sync("sync_coarena", "Sync CoArena Leaderboard", 50),
    _sync("sync_arc_prize", "Sync ARC Prize Leaderboards", 10),
)
