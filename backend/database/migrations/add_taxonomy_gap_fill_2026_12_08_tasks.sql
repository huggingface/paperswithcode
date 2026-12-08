-- Chat lookup-miss taxonomy gap fill (2026-12-07/08 chat health audits): tasks
-- that production chat looked up with pwc_get_task and did not find. Each was
-- checked against every existing task name, slug and keyword first.
--
-- Video Instance Segmentation sits under Video segmentation, next to Referring
-- Video Object Segmentation. Image Clustering sits under Image Classification,
-- next to Multi-View Clustering.
--
-- Keyword choices: bare "VIS" is left out because it also means the visible
-- spectrum (VIS-NIR) and visualization, and "OVIS" collides with the Ovis
-- multimodal LLMs. Bare "deep clustering" is left out because it also covers
-- text, graph and audio clustering, and "visual clustering" is left out
-- because it also means perceived clusters in scatterplots. Hero images were imported separately with
-- import_entity_image.py; their credits are recorded below.

INSERT INTO tasks (
    name, slug, description, keywords, area_id, level, parent_id,
    image_url, image_credit, useful_leaderboards
)
VALUES
(
    'Video Instance Segmentation',
    'video-instance-segmentation',
    'Video instance segmentation (VIS) detects, segments and tracks every object instance of a set of categories through a video, producing one pixel mask per object per frame together with a consistent identity across frames. It extends [Instance Segmentation](/tasks/instance-segmentation) to video and combines it with [Object Tracking](/tasks/object-tracking). Online methods process frames one at a time and associate instances with the previous frames, as in MaskTrack R-CNN, MinVIS and IDOL; offline methods see a whole clip at once and predict spatio-temporal masks with query-based transformers such as VisTR, SeqFormer, Mask2Former-VIS and VITA. Open-vocabulary and unified variants handle unseen categories or share one model with video object and panoptic segmentation. Results are usually reported as mask AP averaged over IoU thresholds on YouTube-VIS 2019/2021/2022 and the heavily occluded OVIS benchmark. It is a subtask of [Video segmentation](/tasks/video-segmentation).',
    'video instance segmentation, online video instance segmentation, offline video instance segmentation, open-vocabulary video instance segmentation, video instance segmentation benchmark, YouTube-VIS',
    (SELECT area_id FROM tasks WHERE slug = 'video-segmentation' LIMIT 1),
    (SELECT level + 1 FROM tasks WHERE slug = 'video-segmentation' LIMIT 1),
    (SELECT id FROM tasks WHERE slug = 'video-segmentation' LIMIT 1),
    NULL,
    '[Video Instance Segmentation](/paper/1905.04804)',
    NULL
),
(
    'Image Clustering',
    'image-clustering',
    'Image clustering groups unlabeled images into semantically meaningful clusters, such as object classes, without using any labels during training. Early approaches ran k-means on hand-crafted or pretrained features; deep methods learn the representation and the cluster assignments jointly, as in DEC, DeepCluster, IIC and SCAN, which first learns features with [self-supervised learning](/methods/self-supervised-learning) and then trains a clustering head on nearest neighbours. Recent work clusters the embeddings of foundation models such as CLIP and DINO, or uses text from vision-language models to name and refine the clusters. The number of clusters is usually given, and results are reported as clustering accuracy (ACC, after Hungarian matching to the true classes), normalized mutual information (NMI) and adjusted Rand index (ARI) on CIFAR-10, CIFAR-100-20, STL-10, ImageNet-10 and ImageNet subsets. It is the unsupervised counterpart of [Image Classification](/tasks/image-classification) and related to [Multi-View Clustering](/tasks/multi-view-clustering).',
    'image clustering, deep image clustering, unsupervised image clustering, clustering images, image cluster analysis, unsupervised image classification',
    (SELECT area_id FROM tasks WHERE slug = 'image-classification' LIMIT 1),
    (SELECT level + 1 FROM tasks WHERE slug = 'image-classification' LIMIT 1),
    (SELECT id FROM tasks WHERE slug = 'image-classification' LIMIT 1),
    NULL,
    '[SCAN: Learning to Classify Images without Labels](/paper/2005.12320)',
    NULL
)
ON CONFLICT (slug) DO UPDATE SET
    name = EXCLUDED.name,
    description = EXCLUDED.description,
    keywords = EXCLUDED.keywords,
    area_id = EXCLUDED.area_id,
    level = EXCLUDED.level,
    parent_id = EXCLUDED.parent_id,
    image_url = EXCLUDED.image_url,
    image_credit = EXCLUDED.image_credit,
    useful_leaderboards = EXCLUDED.useful_leaderboards,
    updated_at = CURRENT_TIMESTAMP;
