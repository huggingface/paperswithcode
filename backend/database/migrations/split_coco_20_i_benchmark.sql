-- Split COCO-20^i by protocol (requested by the MySAM authors in
-- TilemahosAravanis/MySAM#1). The main coco-20-i board keeps its slug and
-- becomes the standard 1-shot protocol for models trained on each fold's base
-- classes. Two variant boards hold the 5-shot protocol and the one-shot
-- training-free (in-context) protocol used by PerSAM, Matcher, GF-SAM, INSID3
-- and MySAM. All boards use the four-fold mean mIoU on the novel classes.

BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM datasets WHERE slug = 'coco-20-i') THEN
        RAISE EXCEPTION 'COCO-20^i main benchmark precondition failed';
    END IF;
END
$$;

UPDATE datasets SET
    description = 'A few-shot semantic-segmentation benchmark derived from MS COCO: the 80 object classes are partitioned into four folds, with 60 base classes used for training and 20 novel classes held out for testing in each fold. This leaderboard is the standard 1-shot protocol: models are trained on each fold''s base classes, segment a novel class in a query image from one annotated support image, and are scored by mIoU over the novel classes averaged across the four folds. 5-shot results and one-shot results from training-free models that are not trained on COCO-20^i base classes are on separate variant leaderboards.',
    short_description = '1-shot few-shot semantic segmentation on COCO-20^i novel classes, trained on each fold''s base classes; four-fold mean mIoU.',
    split_name = '1-shot, trained on base classes (four-fold mean)',
    updated_at = CURRENT_TIMESTAMP
WHERE slug = 'coco-20-i';

INSERT INTO datasets (
    name, full_name, slug, description, short_description,
    parent_dataset_id, introducing_paper_id, introducing_paper_title, paper_url,
    modalities, split_name, variant_type
)
SELECT
    v.name, v.full_name, v.slug, v.description, v.short_description,
    parent.id, parent.introducing_paper_id, parent.introducing_paper_title,
    parent.paper_url, '["Images"]'::jsonb, v.split_name, 'variant'
FROM datasets parent
CROSS JOIN (VALUES
    (
        'COCO-20^i (5-shot)',
        'COCO-20^i few-shot semantic segmentation benchmark, 5-shot',
        'coco-20-i-5-shot',
        'The 5-shot protocol of COCO-20^i: models trained on each fold''s 60 base classes segment a novel class in a query image from five annotated support images. Scored by mIoU over the 20 novel classes, averaged across the four folds. 1-shot results are on the main COCO-20^i leaderboard.',
        '5-shot few-shot semantic segmentation on COCO-20^i novel classes, trained on each fold''s base classes; four-fold mean mIoU.',
        '5-shot, trained on base classes (four-fold mean)'
    ),
    (
        'COCO-20^i (one-shot, training-free)',
        'COCO-20^i one-shot in-context segmentation without task-specific training',
        'coco-20-i-training-free',
        'One-shot COCO-20^i results from models with no task-specific training on COCO-20^i base classes or other segmentation episodes: frozen foundation models such as SAM, SAM3, DINOv2 or DINOv3 combined training-free, optionally with test-time optimization on the single reference only. Each episode gives one reference image with a mask of a novel class; the score is mIoU over the 20 novel classes, averaged across the four folds, as in PerSAM, Matcher, GF-SAM and INSID3. Models trained on the base classes are on the main COCO-20^i leaderboard.',
        'One-shot COCO-20^i segmentation by training-free models (no training on base classes); four-fold mean mIoU.',
        '1-shot, no training on base classes (training-free / per-reference test-time optimization)'
    )
) AS v(name, full_name, slug, description, short_description, split_name)
WHERE parent.slug = 'coco-20-i'
ON CONFLICT (slug) DO UPDATE SET
    name = EXCLUDED.name,
    full_name = EXCLUDED.full_name,
    description = EXCLUDED.description,
    short_description = EXCLUDED.short_description,
    parent_dataset_id = EXCLUDED.parent_dataset_id,
    split_name = EXCLUDED.split_name,
    variant_type = EXCLUDED.variant_type,
    updated_at = CURRENT_TIMESTAMP;

INSERT INTO task_datasets (task_id, dataset_id, supports_harness)
SELECT t.id, d.id, FALSE
FROM tasks t, datasets d
WHERE t.slug = 'image-segmentation'
  AND d.slug IN ('coco-20-i-5-shot', 'coco-20-i-training-free')
ON CONFLICT (task_id, dataset_id) DO NOTHING;

INSERT INTO task_dataset_metrics (task_id, dataset_id, metric_id)
SELECT t.id, d.id, m.id
FROM tasks t, datasets d, metrics m
WHERE t.slug = 'image-segmentation'
  AND d.slug IN ('coco-20-i-5-shot', 'coco-20-i-training-free')
  AND m.name = 'mIoU'
ON CONFLICT DO NOTHING;

UPDATE evaluations e SET dataset_id = target.id, updated_at = CURRENT_TIMESTAMP
FROM datasets main, datasets target,
    (VALUES
        (39780, 'coco-20-i-5-shot'),
        (39784, 'coco-20-i-5-shot'),
        (39785, 'coco-20-i-5-shot'),
        (40351, 'coco-20-i-5-shot'),
        (51880, 'coco-20-i-training-free')
    ) AS moved(evaluation_id, target_slug)
WHERE main.slug = 'coco-20-i'
  AND target.slug = moved.target_slug
  AND e.id = moved.evaluation_id
  AND e.dataset_id = main.id;

WITH board AS (
    SELECT e.id, e.dataset_id, e.task_id,
        btrim(split_part(split_part(e.metrics ->> 'mIoU', '±', 1), '+/-', 1)) AS raw
    FROM evaluations e
    JOIN datasets d ON d.id = e.dataset_id
    WHERE d.slug IN ('coco-20-i', 'coco-20-i-5-shot', 'coco-20-i-training-free')
),
parsed AS (
    SELECT id, dataset_id, task_id,
        CASE
            WHEN raw ~ '^[-+]?([0-9]+[.]?[0-9]*|[.][0-9]+)([eE][-+]?[0-9]+)?$'
                THEN raw::numeric
            WHEN raw ~ '^[-+]?[0-9]*,[0-9]+$'
                THEN replace(raw, ',', '.')::numeric
        END AS score
    FROM board
),
ranked AS (
    SELECT id, CASE WHEN score IS NOT NULL THEN RANK() OVER (
        PARTITION BY dataset_id, task_id, score IS NOT NULL
        ORDER BY score DESC
    ) END AS new_rank
    FROM parsed
)
UPDATE evaluations e SET best_rank = ranked.new_rank
FROM ranked
WHERE e.id = ranked.id
  AND e.best_rank IS DISTINCT FROM ranked.new_rank;

COMMIT;
