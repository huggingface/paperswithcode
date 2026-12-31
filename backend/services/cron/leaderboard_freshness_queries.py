"""Durable-data freshness SQL for leaderboard sync jobs, keyed by job id."""

from __future__ import annotations

LEADERBOARD_FRESHNESS_QUERIES: dict[str, str] = {
    "sync_3d_arena": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = '3d-arena-iso3d-living'
              AND e.best_metric = 'Elo (live, external)'
              AND e.source_url =
                  'https://huggingface.co/spaces/3d-arena/3d-arena'
        """,
    "sync_tabarena": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations,
                   min(e.updated_at) AS oldest_write,
                   count(*) FILTER (
                     WHERE e.updated_at IS NULL OR
                           e.updated_at <= now() - interval '2 hours 30 minutes'
                   ) AS stale_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            JOIN tasks t ON t.id = e.task_id
            WHERE d.slug = 'tabarena-v0-1'
              AND t.slug = 'tabular-learning'
              AND e.methodology LIKE
                  'Managed by the Papers with Code TabArena live sync.%'
              AND e.best_metric = 'Elo'
              AND e.source_url =
                  'https://huggingface.co/spaces/TabArena/leaderboard'
        """,
    "sync_tabular_benchmarks": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations,
                   count(DISTINCT d.slug) AS matched_benchmarks
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug IN (
                'talent', 'multabench-text', 'multabench-image', 'strable'
            )
              AND e.methodology LIKE 'Managed by the Papers with Code % live sync.%'
        """,
    "sync_open_asr": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'open-asr-leaderboard'
              AND e.best_metric = 'WER'
              AND e.source_url =
                  'https://huggingface.co/spaces/hf-audio/open_asr_leaderboard'
              AND e.methodology LIKE
                  'Managed by the Papers with Code Open ASR live sync.%'
        """,
    "sync_open_tts": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations,
                   count(DISTINCT d.slug) AS matched_benchmarks
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug IN (
                'open-tts-leaderboard',
                'open-tts-leaderboard-all-languages'
            )
              AND e.best_metric = 'WER'
              AND e.source_url =
                  'https://huggingface.co/spaces/hf-audio/open_tts_leaderboard'
              AND e.methodology LIKE
                  'Managed by the Papers with Code Open TTS live sync.%'
        """,
    "sync_mmteb_overall": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN tasks t ON t.id = e.task_id
            JOIN datasets d ON d.id = e.dataset_id
            WHERE t.slug = 'embedding-models'
              AND d.slug = 'mmteb-v2'
              AND e.best_metric = 'MMTEB Score'
              AND e.methodology LIKE
                  'Managed by the Papers with Code MMTEB v2 live sync.%'
        """,
    "sync_mmeb_v2": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN tasks t ON t.id = e.task_id
            JOIN datasets d ON d.id = e.dataset_id
            WHERE t.slug = 'embedding-models'
              AND d.slug = 'mmeb-v2'
              AND e.best_metric = 'MMEB-v2 Score'
              AND e.methodology LIKE
                  'Managed by the Papers with Code MMEB live sync.%'
        """,
    "sync_mmeb_v3": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN tasks t ON t.id = e.task_id
            JOIN datasets d ON d.id = e.dataset_id
            WHERE t.slug = 'embedding-models'
              AND d.slug = 'mmeb-v3'
              AND e.best_metric = 'MMEB-v3 Score'
              AND e.methodology LIKE
                  'Managed by the Papers with Code MMEB live sync.%'
        """,
    "sync_deepswe": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'deepswe'
              AND e.best_metric = 'Pass@1'
              AND e.source_url = 'https://deepswe.datacurve.ai/'
              AND e.methodology LIKE
                  'Managed by the Papers with Code DeepSWE live sync.%'
        """,
    "sync_artificial_analysis": """
            WITH managed_evaluations AS (
              SELECT d.slug AS dataset_slug, e.updated_at
              FROM evaluations e
              JOIN datasets d ON d.id = e.dataset_id
              WHERE d.slug IN (
                    'artificial-analysis-intelligence-index',
                    'artificial-analysis-agentic-index',
                    'artificial-analysis-provider-voice-tts-arena',
                    'artificial-analysis-decision-index'
                  )
                AND (
                    (
                      e.best_metric = 'Score'
                      AND e.source_url LIKE
                          'https://artificialanalysis.ai/models/%'
                      AND e.methodology LIKE
                          'Managed by the Papers with Code Artificial Analysis live sync.%'
                    )
                    OR
                    (
                      e.best_metric = 'Quality Elo'
                      AND e.source_url LIKE
                          'https://artificialanalysis.ai/text-to-speech/models/%'
                      AND e.methodology LIKE
                          'Managed by the Papers with Code Artificial Analysis TTS live sync.%'
                    )
                    OR
                    (
                      e.best_metric = 'Score'
                      AND e.methodology LIKE
                          'Managed by the Papers with Code Artificial Analysis Decision Index live sync.%'
                    )
                  )
            ),
            -- The sync skips an index Artificial Analysis withdraws entirely
            -- (Agentic since 2026-10-29), so it is expected only while it
            -- still has managed rows.
            expected_datasets AS (
              SELECT slug
              FROM (
                VALUES
                  ('artificial-analysis-intelligence-index'),
                  ('artificial-analysis-provider-voice-tts-arena'),
                  ('artificial-analysis-decision-index')
              ) AS always_published(slug)
              UNION
              SELECT DISTINCT dataset_slug
              FROM managed_evaluations
              WHERE dataset_slug = 'artificial-analysis-agentic-index'
            )
            SELECT max(updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE updated_at > now() - interval '3 hours'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations,
                   count(*) FILTER (
                     WHERE updated_at IS NULL
                        OR updated_at <= now() - interval '3 hours'
                   ) AS stale_evaluations,
                   (
                     SELECT count(*)
                     FROM expected_datasets expected
                     WHERE NOT EXISTS (
                       SELECT 1
                       FROM managed_evaluations fresh
                       WHERE fresh.dataset_slug = expected.slug
                         AND fresh.updated_at > now() - interval '3 hours'
                     )
                   ) AS missing_fresh_datasets
            FROM managed_evaluations
        """,
    "sync_programbench": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'programbench'
              AND e.best_metric = 'Resolved'
              AND e.source_url LIKE 'https://programbench.com/run/%'
              AND e.methodology LIKE
                  'Managed by the Papers with Code ProgramBench live sync.%'
        """,
    "sync_parsebench": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'parsebench'
              AND e.best_metric = 'Overall (ParseBench)'
              AND e.methodology LIKE
                  'Managed by the Papers with Code ParseBench live sync.%'
        """,
    "sync_parsebench_2": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'parsebench-2'
              AND e.best_metric = 'Overall (ParseBench-2)'
              AND e.methodology LIKE
                  'Managed by the Papers with Code ParseBench-2 live sync.%'
        """,
    "sync_extractbench": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'extractbench'
              AND e.best_metric = 'Value F1'
              AND e.methodology LIKE
                  'Managed by the Papers with Code ExtractBench live sync.%'
        """,
    "sync_physics_iq_verified": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'physics-iq-verified'
              AND e.methodology LIKE
                  'Managed by the Papers with Code Physics-IQ Verified live sync.%'
        """,
    "sync_vals_finance_agent": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'finance-agent-v2'
              AND e.methodology LIKE
                  'Managed by the Papers with Code Vals AI Finance Agent v2 live sync.%'
        """,
    "sync_surge_chartography": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'chartography'
              AND e.methodology LIKE
                  'Managed by the Papers with Code Surge AI Chartography live sync.%'
        """,
    "sync_swe_marathon": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'swe-marathon'
              AND e.methodology LIKE
                  'Managed by the Papers with Code Abundant AI SWE-Marathon live sync.%'
        """,
    "sync_jevbench": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'jevbench'
              AND e.methodology LIKE
                  'Managed by the Papers with Code Benchmark Heaven JevBench live sync.%'
        """,
    "sync_sle": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug IN (
                    'science-s-last-exam-sle',
                    'sle-hypothesis-discovery',
                    'sle-protocol-planning',
                    'sle-scientific-computing',
                    'sle-scientific-software-operation',
                    'sle-experiment-observation'
                  )
              AND e.methodology LIKE
                  'Managed by the Papers with Code Science''s Last Exam live sync.%'
        """,
    "sync_hfe": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'humanitys-first-exam-hfe'
              AND e.methodology LIKE
                  'Managed by the Papers with Code HFE live sync.%'
        """,
    "sync_rsi_exam": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'rsi-exam'
              AND e.methodology LIKE
                  'Managed by the Papers with Code RSI-Exam live sync.%'
        """,
    "sync_frontier_rsi": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'frontier-rsi'
              AND e.methodology LIKE
                  'Managed by the Papers with Code FrontierRSI%'
        """,
    "sync_rsi_inference": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug IN ('rsi-inference-bench', 'rsi-inference-bench-model-support', 'rsi-inference-bench-optimization')
              AND e.methodology LIKE
                  'Managed by the Papers with Code RSI-Inference Bench%'
        """,
    "sync_rsi_infra": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'rsi-infra-bench'
              AND e.methodology LIKE
                  'Managed by the Papers with Code RSI-Infra Bench%'
        """,
    "sync_frontiercs_2": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'frontiercs-2'
              AND e.methodology LIKE
                  'Managed by the Papers with Code FrontierCS 2 live sync.%'
        """,
    "sync_vals_index": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'vals-index-v2-2'
              AND e.methodology LIKE
                  'Managed by the Papers with Code Vals AI Vals Index live sync.%'
        """,
    "sync_swe_sweep": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'swe-sweep'
              AND e.methodology LIKE
                  'Managed by the Papers with Code SWE-sweep live sync.%'
        """,
    "sync_vending_bench_2": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'vending-bench-2'
              AND e.methodology LIKE
                  'Managed by the Papers with Code Andon Labs Vending-Bench 2 live sync.%'
        """,
    "sync_blueprint_bench_2": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'blueprint-bench-2'
              AND e.methodology LIKE
                  'Managed by the Papers with Code Andon Labs Blueprint-Bench 2 live sync.%'
        """,
    "sync_riemann_bench": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'riemann-bench'
              AND e.methodology LIKE
                  'Managed by the Papers with Code Surge AI Riemann-Bench live sync.%'
        """,
    "sync_cwe_bench": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'cwe-bench-v2'
              AND e.methodology LIKE
                  'Managed by the Papers with Code Collinear AI CWE-bench v2 live sync.%'
        """,
    "sync_exploitgym": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'exploitgym'
              AND e.methodology LIKE
                  'Managed by the Papers with Code ExploitGym live sync.%'
        """,
    "sync_cybergym": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'cybergym'
              AND e.methodology LIKE
                  'Managed by the Papers with Code CyberGym live sync.%'
        """,
    "sync_patcheval_verified": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'patcheval-verified'
              AND e.methodology LIKE
                  'Managed by the Papers with Code PatchEval-Verified live sync.%'
        """,
    "sync_critpt": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '4 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'critpt'
              AND e.methodology LIKE
                  'Managed by the Papers with Code Artificial Analysis CritPt live sync.%'
        """,
    "sync_critpt_v2": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '4 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'critpt-v2'
              AND e.methodology LIKE
                  'Managed by the Papers with Code Artificial Analysis CritPt v2 live sync.%'
        """,
    "sync_terminal_bench_science": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '4 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'terminal-bench-science-0-1'
              AND e.methodology LIKE
                  'Managed by the Papers with Code Artificial Analysis Terminal-Bench-Science live sync.%'
        """,
    "sync_frontiercode": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'frontiercode-2-0'
              AND e.best_metric = 'Score'
              AND e.source_url = 'https://cognition.com/frontiercode'
              AND e.methodology LIKE
                  'Managed by the Papers with Code FrontierCode live sync.%'
        """,
    "sync_coarena": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug = 'coarena'
              AND e.best_metric = 'Elo (live, external)'
              AND e.source_url = 'https://coarena.ai/leaderboard'
              AND e.methodology LIKE
                  'Managed by the Papers with Code CoArena live sync.%'
        """,
    "sync_arc_prize": """
            SELECT max(e.updated_at) AS last_write,
                   count(*) FILTER (
                     WHERE e.updated_at > now() - interval '2 hours 30 minutes'
                   ) AS recent_writes,
                   count(*) AS matched_evaluations
            FROM evaluations e
            JOIN datasets d ON d.id = e.dataset_id
            WHERE d.slug IN ('arc-agi', 'arc-agi-2', 'arc-agi-3')
              AND e.methodology LIKE
                  'Managed by the Papers with Code ARC Prize live sync.%'
        """,
}
