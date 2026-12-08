-- PerSeg benchmark on Personalized Segmentation, introduced by PerSAM
-- (arXiv 2305.03048). The leaderboard metric is mIoU over the 40 objects,
-- the headline metric of the source paper and of later PerSeg results.

INSERT INTO datasets (
    name, full_name, slug, description, short_description, url, homepage,
    introducing_paper_id, introducing_paper_title, paper_url,
    introduced_date, introduced_year, modalities
)
SELECT
    'PerSeg',
    'PerSeg: Personalized Object Segmentation',
    'perseg',
    'PerSeg is a one-shot personalized object segmentation benchmark of 40 specific objects, including everyday items, animals and buildings, collected from the training images of subject-driven diffusion works such as DreamBooth. Each object has 5-7 images showing it in different poses or scenes, with mask annotations. A method receives one image with the mask of the object and must segment that same object in the other images. Results are reported as mIoU (and bIoU) averaged over objects, on test images that contain the object.',
    'One-shot segmentation of 40 specific objects from a single masked reference image, scored by mIoU.',
    'https://github.com/ZrrSkywalker/Personalize-SAM',
    'https://github.com/ZrrSkywalker/Personalize-SAM',
    p.id,
    p.title,
    'https://paperswithcode.co/paper/' || p.arxiv_id,
    DATE '2023-05-04',
    2023,
    '["Images"]'::jsonb
FROM papers p
WHERE p.arxiv_id = '2305.03048' AND p.is_latest_version
ORDER BY p.id DESC
LIMIT 1
ON CONFLICT DO NOTHING;

UPDATE datasets d SET
    introducing_paper_id = p.id,
    introducing_paper_title = p.title,
    paper_url = 'https://paperswithcode.co/paper/' || p.arxiv_id,
    updated_at = CURRENT_TIMESTAMP
FROM papers p
WHERE d.slug = 'perseg' AND p.arxiv_id = '2305.03048' AND p.is_latest_version;

INSERT INTO task_datasets (task_id, dataset_id, supports_harness)
SELECT t.id, d.id, FALSE
FROM tasks t, datasets d
WHERE t.slug = 'personalized-segmentation' AND d.slug = 'perseg'
ON CONFLICT (task_id, dataset_id) DO NOTHING;

INSERT INTO task_dataset_metrics (task_id, dataset_id, metric_id)
SELECT t.id, d.id, m.id
FROM tasks t, datasets d, metrics m
WHERE t.slug = 'personalized-segmentation' AND d.slug = 'perseg'
  AND m.name = 'mIoU'
ON CONFLICT DO NOTHING;

INSERT INTO paper_tasks (paper_id, task_id, source)
SELECT p.id, t.id, 'manual'
FROM papers p, tasks t
WHERE p.arxiv_id = '2305.03048' AND p.is_latest_version
  AND t.slug = 'personalized-segmentation'
ON CONFLICT (paper_id, task_id) DO UPDATE SET source = 'manual';
