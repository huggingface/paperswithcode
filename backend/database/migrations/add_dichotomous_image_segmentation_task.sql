-- Dichotomous Image Segmentation task, a subtask of Image segmentation
-- (community submission 2164 by the BiRefNet authors). DIS was introduced
-- with the DIS5K dataset by IS-Net (arXiv 2203.03041).
INSERT INTO tasks (
    name, slug, description, keywords, area_id, level, parent_id,
    image_url, image_credit, useful_leaderboards
)
VALUES (
    'Dichotomous Image Segmentation',
    'dichotomous-image-segmentation',
    'Dichotomous image segmentation (DIS) separates the foreground object or objects in a high-resolution natural image from the background with highly accurate, fine-grained masks, regardless of the object''s category or whether it is salient, camouflaged or meticulous. Targets include thin structures such as wires, chairs, fences and plants, so models must preserve both global object shape and pixel-level boundary detail at resolutions of 1024px and above. Methods are evaluated on DIS5K by max F-measure, weighted F-measure, structure and enhanced-alignment measures, MAE and human correction effort. DIS generalizes [Camouflaged Object Detection](/tasks/camouflaged-object-detection) and salient object detection within [Image Segmentation](/tasks/image-segmentation).',
    'dichotomous image segmentation, dichotomous segmentation, high-resolution dichotomous image segmentation, highly accurate dichotomous image segmentation, DIS5K, high-precision foreground segmentation',
    (SELECT area_id FROM tasks WHERE slug = 'image-segmentation' LIMIT 1),
    (SELECT level + 1 FROM tasks WHERE slug = 'image-segmentation' LIMIT 1),
    (SELECT id FROM tasks WHERE slug = 'image-segmentation' LIMIT 1),
    NULL,
    '[Highly Accurate Dichotomous Image Segmentation](/paper/2203.03041)',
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
WHERE p.arxiv_id IN ('2203.03041', '2401.03407', '2611.11272')
  AND p.is_latest_version
  AND t.slug = 'dichotomous-image-segmentation'
ON CONFLICT (paper_id, task_id) DO UPDATE SET source = 'manual';
