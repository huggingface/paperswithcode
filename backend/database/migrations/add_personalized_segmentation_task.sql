-- Personalized Segmentation task, a subtask of Image segmentation next to
-- Few-Shot Segmentation (requested by the MySAM authors in
-- TilemahosAravanis/MySAM#1).
INSERT INTO tasks (
    name, slug, description, keywords, area_id, level, parent_id,
    image_url, image_credit, useful_leaderboards
)
VALUES (
    'Personalized Segmentation',
    'personalized-segmentation',
    'Personalized segmentation segments one specific object instance, such as "my dog" or "my mug", rather than a whole semantic class. Given a single reference image with a mask of the object, a model must segment every occurrence of that same object in new images and predict nothing when it is absent, even when look-alike objects of the same category are present. Methods typically adapt promptable segmenters such as SAM, either training-free or by optimizing a few parameters or prompts per object, and are evaluated by mIoU on benchmarks such as PerSeg. It is the instance-level counterpart of [Few-Shot Segmentation](/tasks/few-shot-segmentation) within [Image Segmentation](/tasks/image-segmentation).',
    'personalized segmentation, personalized object segmentation, personalized image segmentation, personalised segmentation, one-shot personalized segmentation, instance-level in-context segmentation, PerSeg, PerMIS',
    (SELECT area_id FROM tasks WHERE slug = 'image-segmentation' LIMIT 1),
    (SELECT level + 1 FROM tasks WHERE slug = 'image-segmentation' LIMIT 1),
    (SELECT id FROM tasks WHERE slug = 'image-segmentation' LIMIT 1),
    NULL,
    '[Personalize Segment Anything Model with One Shot](/paper/2305.03048)',
    NULL
)
ON CONFLICT (slug) DO UPDATE SET
    name = EXCLUDED.name,
    description = EXCLUDED.description,
    keywords = EXCLUDED.keywords,
    area_id = EXCLUDED.area_id,
    level = EXCLUDED.level,
    parent_id = EXCLUDED.parent_id,
    image_credit = EXCLUDED.image_credit,
    useful_leaderboards = EXCLUDED.useful_leaderboards,
    updated_at = CURRENT_TIMESTAMP;

INSERT INTO paper_tasks (paper_id, task_id, source)
SELECT p.id, t.id, 'manual'
FROM papers p, tasks t
WHERE p.arxiv_id IN ('2305.03048', '2405.18025', '2603.28480', '2612.01964')
  AND p.is_latest_version
  AND t.slug = 'personalized-segmentation'
ON CONFLICT (paper_id, task_id) DO UPDATE SET source = 'manual';

INSERT INTO paper_tasks (paper_id, task_id, source)
SELECT p.id, t.id, 'manual'
FROM papers p, tasks t
WHERE p.source = 'external'
  AND p.source_url = 'https://eccv.ecva.net/virtual/2026/poster/3520'
  AND t.slug = 'personalized-segmentation'
ON CONFLICT (paper_id, task_id) DO UPDATE SET source = 'manual';
