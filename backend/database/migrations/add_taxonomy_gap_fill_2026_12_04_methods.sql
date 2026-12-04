-- Chat lookup-miss taxonomy gap fill (2026-12-04 chat health audit): methods
-- that production chat looked up with pwc_get_method between 2026-11-24 and
-- 2026-12-04 and did not find.
--
-- CBAM, MAML, PointNet and PointNet++ have arXiv source papers, so they get an
-- "Introduced" banner and citation links. Boosting and Apriori predate arXiv:
-- source_paper_id stays NULL and source_url points to the introducing paper.
-- Metric learning grew out of many earlier works and has no single introducing
-- paper, so its source is a survey. These three rely on long-form keywords only:
-- bare "boosting" also means "improving" and is left out.
--
-- "Linear probing" was a lookup miss for the existing Probing method, so it is
-- added there as an alias; its "probing" keyword already matches it. "Efficient attention" is too vague to be
-- one method and is not added. Hero images were imported separately with
-- import_entity_image.py; credits are recorded below.

INSERT INTO methods (
    slug, name, full_name, description, keywords,
    area_id, introduced_year, source_paper_id, source_url, source_title,
    code_snippet_url, image_url, image_credit, abstract_linking, aliases
)
VALUES
(
    'cbam',
    'CBAM',
    'Convolutional Block Attention Module (CBAM)',
    'CBAM is a lightweight attention module for convolutional networks that refines an intermediate feature map with two attention steps in sequence. Channel attention pools each channel with both average and max pooling, passes both descriptors through a shared MLP, and reweights the channels. Spatial attention then pools along the channel axis, applies a 7x7 convolution, and reweights each spatial position. It extends the channel-only [Squeeze-and-Excitation](/methods/squeeze-and-excitation) block with a spatial branch and max pooling, can be inserted into any CNN block at negligible cost, and in the source paper improved ImageNet classification and MS COCO and VOC detection for ResNet, WideResNet, ResNeXt and MobileNet backbones.',
    'CBAM, Convolutional Block Attention Module, convolutional block attention module',
    (SELECT id FROM areas WHERE name = 'Vision' LIMIT 1),
    2018,
    (SELECT id FROM papers WHERE arxiv_id = '1807.06521' ORDER BY is_latest_version DESC, id DESC LIMIT 1),
    NULL,
    'CBAM: Convolutional Block Attention Module',
    'https://github.com/Jongchan/attention-module',
    NULL,
    '[CBAM: Convolutional Block Attention Module](/paper/1807.06521)',
    'always',
    ARRAY[]::text[]
),
(
    'maml',
    'MAML',
    'Model-Agnostic Meta-Learning (MAML)',
    'Model-Agnostic Meta-Learning (MAML) learns an initialization of a model''s parameters from which a few gradient steps on a small amount of data from a new task give good performance. During meta-training it samples tasks, adapts a copy of the parameters to each task with one or more inner gradient steps on its support set, evaluates the adapted parameters on the task''s query set, and updates the shared initialization by differentiating through the inner updates. Because it only assumes a model trained by gradient descent, it applies unchanged to few-shot classification, regression and reinforcement learning. First-order MAML drops the second derivatives, and later variants such as Reptile, MAML++ and ANIL simplify or stabilize it.',
    'MAML, model-agnostic meta-learning, Model-Agnostic Meta-Learning, model agnostic meta-learning, model-agnostic meta learning',
    (SELECT id FROM areas WHERE name = 'General' LIMIT 1),
    2017,
    (SELECT id FROM papers WHERE arxiv_id = '1703.03400' ORDER BY is_latest_version DESC, id DESC LIMIT 1),
    NULL,
    'Model-Agnostic Meta-Learning for Fast Adaptation of Deep Networks',
    'https://github.com/cbfinn/maml',
    NULL,
    '[Model-Agnostic Meta-Learning for Fast Adaptation of Deep Networks](/paper/1703.03400)',
    'always',
    ARRAY[]::text[]
),
(
    'pointnet',
    'PointNet',
    'PointNet',
    'PointNet is a neural network that consumes a raw, unordered point cloud directly instead of voxelizing it or rendering it to images. Each point''s coordinates go through the same shared MLP, and a symmetric max-pooling over all points produces a global feature that does not depend on the order of the points. Small T-Net networks predict input and feature-space alignment transforms. For classification the global feature feeds an MLP head; for part and semantic segmentation it is concatenated back onto each point''s features. PointNet does not model local neighbourhoods, which [PointNet++](/methods/pointnet-plus-plus) adds, and it remains a standard backbone and baseline for 3D classification and segmentation.',
    'PointNet',
    (SELECT id FROM areas WHERE name = 'Vision' LIMIT 1),
    2016,
    (SELECT id FROM papers WHERE arxiv_id = '1612.00593' ORDER BY is_latest_version DESC, id DESC LIMIT 1),
    NULL,
    'PointNet: Deep Learning on Point Sets for 3D Classification and Segmentation',
    'https://github.com/charlesq34/pointnet',
    NULL,
    '[PointNet: Deep Learning on Point Sets for 3D Classification and Segmentation](/paper/1612.00593)',
    'always',
    ARRAY[]::text[]
),
(
    'pointnet-plus-plus',
    'PointNet++',
    'PointNet++',
    'PointNet++ applies [PointNet](/methods/pointnet) hierarchically so a point-cloud network can learn local geometric features at increasing scales. Each set-abstraction level samples centroids with farthest point sampling, groups neighbouring points within a radius (ball query), and encodes each group with a small PointNet. Multi-scale and multi-resolution grouping handle point clouds whose density varies. For segmentation, feature propagation layers interpolate the features back to the original points with skip connections. It improved on PointNet for classification on ModelNet40 and for semantic segmentation of ScanNet scenes, and its set-abstraction layer is a common building block in later 3D detectors and point-cloud backbones.',
    'PointNet++, PointNet2, PointNet-2',
    (SELECT id FROM areas WHERE name = 'Vision' LIMIT 1),
    2017,
    (SELECT id FROM papers WHERE arxiv_id = '1706.02413' ORDER BY is_latest_version DESC, id DESC LIMIT 1),
    NULL,
    'PointNet++: Deep Hierarchical Feature Learning on Point Sets in a Metric Space',
    'https://github.com/charlesq34/pointnet2',
    NULL,
    '[PointNet++: Deep Hierarchical Feature Learning on Point Sets in a Metric Space](/paper/1706.02413)',
    'always',
    ARRAY[]::text[]
),
(
    'metric-learning',
    'Metric Learning',
    'Metric Learning',
    'Metric learning learns a distance function, or an embedding in which Euclidean or cosine distance is meaningful, so that similar examples end up close together and dissimilar ones far apart. Classic methods learn a Mahalanobis distance from pairwise or triplet constraints. Deep metric learning trains a neural network embedding with contrastive (pairwise) loss, triplet loss, as popularized for faces by [FaceNet](/paper/1503.03832) and for person re-identification by [In Defense of the Triplet Loss](/paper/1703.07737), N-pair and proxy-based losses, or margin-based softmax losses such as ArcFace. Hard-negative mining is often decisive. It underlies face verification, person re-identification, image retrieval, few-shot learning and clustering, and is closely related to [Contrastive learning](/methods/contrastive-learning).',
    'metric learning, deep metric learning, distance metric learning',
    (SELECT id FROM areas WHERE name = 'General' LIMIT 1),
    NULL,
    NULL,
    'https://arxiv.org/abs/1306.6709',
    'A Survey on Metric Learning for Feature Vectors and Structured Data',
    NULL,
    NULL,
    '[FaceNet: A Unified Embedding for Face Recognition and Clustering](/paper/1503.03832)',
    'always',
    ARRAY['Deep Metric Learning', 'Distance Metric Learning']
),
(
    'boosting',
    'Boosting',
    'Boosting',
    'Boosting is an ensemble technique that turns many weak learners, models only slightly better than chance, into a strong one by training them one after another so that each focuses on the mistakes of the ensemble so far, then combining their predictions in a weighted vote or sum. Schapire proved in 1990 that weak learnability implies strong learnability. [AdaBoost](/methods/adaboost) made boosting practical by reweighting misclassified examples, and gradient boosting generalized it to any differentiable loss by fitting each new learner to the negative gradient. [Gradient Boosted Decision Trees](/methods/gbdt) and their implementations [XGBoost](/methods/xgboost), LightGBM and CatBoost remain strong baselines for tabular data.',
    'boosting algorithm, boosting algorithms, boosting ensemble, boosting ensembles',
    (SELECT id FROM areas WHERE name = 'General' LIMIT 1),
    1990,
    NULL,
    'https://doi.org/10.1007/BF00116037',
    'The Strength of Weak Learnability',
    NULL,
    NULL,
    '[Ensemble Boosting](https://commons.wikimedia.org/wiki/File:Ensemble_Boosting.svg), Sirakorn, CC BY-SA 4.0',
    'judge',
    ARRAY[]::text[]
),
(
    'apriori',
    'Apriori',
    'Apriori Algorithm',
    'Apriori finds frequent itemsets in a transaction database, such as products often bought together, and derives association rules from them. It counts items level by level: frequent itemsets of size k are joined to generate candidates of size k+1, and any candidate with an infrequent subset is pruned, because every subset of a frequent itemset must itself be frequent (the Apriori property). A database pass then counts the surviving candidates against the minimum support. Rules whose confidence exceeds a threshold are read off the frequent itemsets. FP-Growth and Eclat later avoided its repeated passes and candidate generation, but Apriori remains the standard introduction to association rule mining and market-basket analysis.',
    'Apriori, Apriori algorithm, apriori algorithm',
    (SELECT id FROM areas WHERE name = 'Other' LIMIT 1),
    1994,
    NULL,
    'https://www.vldb.org/conf/1994/P487.PDF',
    'Fast Algorithms for Mining Association Rules',
    NULL,
    NULL,
    '[APriori](https://commons.wikimedia.org/wiki/File:APriori.png), Mitchwess, CC BY-SA 4.0',
    'always',
    ARRAY[]::text[]
)
ON CONFLICT (slug) DO UPDATE SET
    name = EXCLUDED.name,
    full_name = EXCLUDED.full_name,
    description = EXCLUDED.description,
    keywords = EXCLUDED.keywords,
    area_id = EXCLUDED.area_id,
    introduced_year = EXCLUDED.introduced_year,
    source_paper_id = EXCLUDED.source_paper_id,
    source_url = EXCLUDED.source_url,
    source_title = EXCLUDED.source_title,
    code_snippet_url = EXCLUDED.code_snippet_url,
    image_credit = EXCLUDED.image_credit,
    abstract_linking = EXCLUDED.abstract_linking,
    aliases = EXCLUDED.aliases,
    updated_at = CURRENT_TIMESTAMP;

INSERT INTO paper_methods (paper_id, method_id)
SELECT source_paper_id, id FROM methods
WHERE slug IN ('cbam', 'maml', 'pointnet', 'pointnet-plus-plus') AND source_paper_id IS NOT NULL
ON CONFLICT (paper_id, method_id) DO NOTHING;

UPDATE methods
SET aliases = ARRAY['Linear Probing', 'Linear Probe'],
    updated_at = CURRENT_TIMESTAMP
WHERE slug = 'probing';
