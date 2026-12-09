-- Benchmarks approved from community submissions on 2026-12-09:
--   Orbia (submission 2154): 3D consistency of interactive video world models,
--     introduced by arXiv 2610.20693; leaderboard metric is the 0-100 Overall
--     score (Score), the weighted aggregate of its six tiers.
--   MA-52 (submission 2127): micro-action recognition, introduced by
--     arXiv 2403.05234; leaderboard metric is F1 Mean, the mean of body- and
--     action-level macro and micro F1 that MA-52 papers report as headline.
--   QwenClawBench (submission 2146): Qwen's real-user-distribution Claw agent
--     benchmark, reported by Qwen3.6 model cards and later papers; it has no
--     source paper, so like PinchBench it links to the dataset instead.

INSERT INTO metrics (name, full_name, direction, scale, description)
SELECT
    'F1 Mean',
    'F1 Mean (body and action macro/micro F1)',
    'higher_is_better',
    '0-100',
    'Mean of macro and micro F1 at body-part and action granularity, the headline micro-action recognition metric on MA-52.'
WHERE NOT EXISTS (SELECT 1 FROM metrics WHERE name = 'F1 Mean');

INSERT INTO datasets (
    name, full_name, slug, description, short_description, url, homepage, hf_url,
    introducing_paper_id, introducing_paper_title, paper_url,
    introduced_date, introduced_year, modalities
)
SELECT
    'Orbia',
    'Orbia: Do Generated Videos Form a Consistent 3D World?',
    'orbia',
    'Orbia evaluates the 3D consistency of interactive video world models. Its 720 instances span indoor and outdoor scenes and six exploration-and-revisit protocols, including minute-long explorations, and test input preservation, generated-content persistence and 3D self-consistency alongside control alignment, visual quality and temporal stability. The Overall score (0-100, higher is better) weights control and visual quality by 25% each, the three consistency tiers by 10% each and temporal stability by 20%.',
    '3D consistency benchmark for interactive video world models: 720 instances, six exploration-and-revisit protocols, Overall score.',
    'https://orbia-bench.github.io',
    'https://orbia-bench.github.io',
    'https://huggingface.co/datasets/Orbia/Orbia',
    p.id,
    p.title,
    'https://paperswithcode.co/paper/' || p.arxiv_id,
    DATE '2026-10-14',
    2026,
    '["Videos"]'::jsonb
FROM papers p
WHERE p.arxiv_id = '2610.20693' AND p.is_latest_version
ORDER BY p.id DESC
LIMIT 1
ON CONFLICT DO NOTHING;

INSERT INTO datasets (
    name, full_name, slug, description, short_description, url, homepage,
    introducing_paper_id, introducing_paper_title, paper_url,
    introduced_date, introduced_year, modalities
)
SELECT
    'MA-52',
    'MA-52: Micro-Action-52',
    'ma-52',
    'MA-52 is a whole-body micro-action recognition dataset of 22,422 video clips of 205 participants in psychological interviews, labelled with 52 micro-action categories grouped by 7 body parts. Methods use RGB video or extracted skeletons. Results report Top-1/Top-5 accuracy and macro and micro F1 at body and action level; F1 Mean, the average of those four F1 scores, is the headline metric.',
    'Whole-body micro-action recognition: 22k clips, 52 actions over 7 body parts, F1 Mean.',
    'https://github.com/VUT-HFUT/Micro-Action',
    'https://github.com/VUT-HFUT/Micro-Action',
    p.id,
    p.title,
    'https://paperswithcode.co/paper/' || p.arxiv_id,
    DATE '2024-03-08',
    2024,
    '["Videos"]'::jsonb
FROM papers p
WHERE p.arxiv_id = '2403.05234' AND p.is_latest_version
ORDER BY p.id DESC
LIMIT 1
ON CONFLICT DO NOTHING;

INSERT INTO datasets (
    name, full_name, slug, description, short_description, url, homepage, hf_url,
    introduced_date, introduced_year, modalities
)
VALUES (
    'QwenClawBench',
    'QwenClawBench',
    'qwenclawbench',
    'QwenClawBench is the Qwen team''s Claw agent benchmark drawn from the real-user task distribution of OpenClaw-style personal agents: each task ships a workspace of files, memory and skills, and the agent must complete it with tool calls. Qwen3.6 model cards report it alongside Claw-Eval, and later agent papers report it too. Scores are the benchmark''s 0-100 task score (higher is better).',
    'Claw agent benchmark of real-user tasks with files, memory and skills, reported by Qwen3.6 models.',
    'https://huggingface.co/datasets/skylenage-ai/QwenClawBench',
    'https://huggingface.co/datasets/skylenage-ai/QwenClawBench',
    'https://huggingface.co/datasets/skylenage-ai/QwenClawBench',
    DATE '2026-04-08',
    2026,
    '["Texts"]'::jsonb
)
ON CONFLICT DO NOTHING;

INSERT INTO task_datasets (task_id, dataset_id, supports_harness)
SELECT t.id, d.id, FALSE
FROM tasks t
JOIN datasets d ON (t.slug, d.slug) IN (
    ('world-models', 'orbia'),
    ('action-recognition', 'ma-52'),
    ('agents', 'qwenclawbench')
)
ON CONFLICT (task_id, dataset_id) DO NOTHING;

INSERT INTO task_dataset_metrics (task_id, dataset_id, metric_id)
SELECT t.id, d.id, m.id
FROM tasks t
JOIN datasets d ON (t.slug, d.slug) IN (
    ('world-models', 'orbia'),
    ('action-recognition', 'ma-52'),
    ('agents', 'qwenclawbench')
)
JOIN metrics m ON m.name = CASE d.slug WHEN 'ma-52' THEN 'F1 Mean' ELSE 'Score' END
ON CONFLICT DO NOTHING;

INSERT INTO paper_tasks (paper_id, task_id, source)
SELECT p.id, t.id, 'manual'
FROM papers p
JOIN tasks t ON (p.arxiv_id, t.slug) IN (
    ('2610.20693', 'world-models'),
    ('2403.05234', 'action-recognition'),
    ('2507.21977', 'action-recognition'),
    ('2507.21977', 'skeleton-based-action-recognition')
)
WHERE p.is_latest_version
ON CONFLICT (paper_id, task_id) DO UPDATE SET source = 'manual';
