-- Add ViRA-Bench and ViRA-Bench-Real (arXiv 2611.21605) to Image Understanding.
--
-- Both benchmarks score contrast sets with set accuracy at five pixel budgets
-- (0.5, 1, 2 and 4 MP and each model's maximum resolution). Each leaderboard
-- uses one protocol: the maximum-resolution budget that the paper's abstract
-- headlines. Results at the fixed 0.5-4 MP budgets are not comparable to it and
-- belong on separate variant boards if ever needed. It intentionally adds no
-- evaluation rows.

INSERT INTO metrics (name, full_name, direction, description, scale)
VALUES (
    'Set Accuracy',
    'Contrast-Set Accuracy',
    'higher_is_better',
    'Percentage of contrast sets for which every version of the set (for example the original image and its edited variants) is answered correctly. A set answered from priors rather than the visual evidence counts as wrong; higher is better.',
    '0-100'
)
ON CONFLICT (name) DO UPDATE SET
    full_name = EXCLUDED.full_name,
    direction = EXCLUDED.direction,
    description = EXCLUDED.description,
    scale = EXCLUDED.scale,
    updated_at = CURRENT_TIMESTAMP;

INSERT INTO datasets (
    name, full_name, slug, description, short_description, url, homepage,
    hf_url, introducing_paper_id, introducing_paper_title, paper_url,
    introduced_date, introduced_year, license_name, license_url, modalities
)
SELECT
    v.name,
    v.full_name,
    v.slug,
    v.description,
    v.short_description,
    'https://github.com/huawei-lin/ViRA',
    'https://huggingface.co/datasets/huaweilin/ViRA-Bench',
    'https://huggingface.co/datasets/huaweilin/ViRA-Bench',
    p.id,
    p.title,
    'https://paperswithcode.co/paper/2611.21605',
    DATE '2026-11-16',
    2026,
    'Per-image Creative Commons (see dataset card)',
    'https://huggingface.co/datasets/huaweilin/ViRA-Bench',
    '["image", "text"]'::jsonb
FROM papers p
CROSS JOIN (
    VALUES
        (
            'ViRA-Bench',
            'ViRA-Bench: contrast sets for ultra-high-resolution visual agents',
            'vira-bench',
            'A benchmark of 762 contrast sets on 466 ultra-high-resolution Wikimedia Commons photos of 24 to 108 MP. Each set asks one four-option multiple-choice question about three versions of a photo: the original and two variants in which one small object was redrawn by an image editor (a median of 0.0075% of the photo), so that each version has a different correct answer and a model that guesses from common sense cannot solve the set. Objects are at most 13 px on their longer side at 1 MP and at least 28 px on their shorter side at full resolution, so a model must zoom in to read them. Questions ask for a visible property (458), add one reasoning step (209) or involve several objects (95), and human reviewers checked every question. The metric is set accuracy: the share of sets with all three versions answered correctly. Leaderboard protocol: each model''s maximum input resolution (the Max column of Table 1 of the paper, for example 16.8 MP for Qwen3.5/Qwen3.8-based models and 3.8 MP for Claude Haiku 5.5), which caps the first view and every zoom crop; agents may zoom up to six times; the last answer is scored. This is the budget the paper headlines; results at the fixed 0.5, 1, 2 and 4 MP budgets are not comparable and are not listed here. Use the default configuration of the Hugging Face dataset.',
            '762 three-version contrast sets on 24-108 MP photos that test whether visual agents zoom in and read a tiny edited object instead of guessing.'
        ),
        (
            'ViRA-Bench-Real',
            'ViRA-Bench-Real: photographed contrast sets for ultra-high-resolution visual agents',
            'vira-bench-real',
            'A companion to ViRA-Bench that excludes editing traces: 78 contrast sets photographed without any editing on 234 photos of 45.4 MP taken with a Nikon Z8. Between the three shots of a set only one small object was physically swapped (posters, signs, stickers, labels and small everyday objects, a median of 0.0017% of the photo), so each version has a different correct answer to the same four-option question. The metric is set accuracy: the share of sets with all three versions answered correctly. Leaderboard protocol: each model''s maximum input resolution (the Max column of Table 1 of the paper, for example 16.8 MP for Qwen3.5/Qwen3.8-based models and 3.8 MP for Claude Haiku 5.5), which caps the first view and every zoom crop; agents may zoom up to six times; the last answer is scored. This is the budget the paper headlines; results at the fixed 0.5, 1, 2 and 4 MP budgets are not comparable and are not listed here. Use the real configuration of the Hugging Face dataset.',
            '78 photographed (unedited) three-version contrast sets on 45.4 MP photos that test whether visual agents read a tiny swapped object.'
        )
) AS v(name, full_name, slug, description, short_description)
WHERE p.arxiv_id = '2611.21605'
  AND p.is_latest_version
ON CONFLICT (slug) DO UPDATE SET
    name = EXCLUDED.name,
    full_name = EXCLUDED.full_name,
    description = EXCLUDED.description,
    short_description = EXCLUDED.short_description,
    url = EXCLUDED.url,
    homepage = EXCLUDED.homepage,
    hf_url = EXCLUDED.hf_url,
    introducing_paper_id = EXCLUDED.introducing_paper_id,
    introducing_paper_title = EXCLUDED.introducing_paper_title,
    paper_url = EXCLUDED.paper_url,
    introduced_date = EXCLUDED.introduced_date,
    introduced_year = EXCLUDED.introduced_year,
    license_name = EXCLUDED.license_name,
    license_url = EXCLUDED.license_url,
    modalities = EXCLUDED.modalities,
    updated_at = CURRENT_TIMESTAMP;

INSERT INTO paper_tasks (paper_id, task_id, source)
SELECT p.id, t.id, 'manual'
FROM papers p
CROSS JOIN tasks t
WHERE p.arxiv_id = '2611.21605'
  AND p.is_latest_version
  AND t.slug = 'image-understanding'
ON CONFLICT (paper_id, task_id) DO UPDATE SET source = 'manual';

INSERT INTO task_datasets (task_id, dataset_id, supports_harness)
SELECT t.id, d.id, FALSE
FROM tasks t
CROSS JOIN datasets d
WHERE t.slug = 'image-understanding'
  AND d.slug IN ('vira-bench', 'vira-bench-real')
ON CONFLICT (task_id, dataset_id) DO NOTHING;

INSERT INTO task_dataset_metrics (task_id, dataset_id, metric_id)
SELECT t.id, d.id, m.id
FROM tasks t
CROSS JOIN datasets d
CROSS JOIN metrics m
WHERE t.slug = 'image-understanding'
  AND d.slug IN ('vira-bench', 'vira-bench-real')
  AND m.name = 'Set Accuracy'
ON CONFLICT DO NOTHING;
