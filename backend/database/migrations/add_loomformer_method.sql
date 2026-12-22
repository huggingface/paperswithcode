-- Add LoomFormer, introduced in arXiv 2611.30634.
-- Requested by the authors (Caiyun-AI/LoomFormer#1).

INSERT INTO methods (
    slug,
    name,
    full_name,
    description,
    keywords,
    area_id,
    introduced_year,
    source_paper_id,
    source_url,
    source_title,
    code_snippet_url,
    image_url,
    image_credit,
    abstract_linking,
    aliases
)
VALUES (
    'loomformer',
    'LoomFormer',
    'LoomFormer (Loom Attention)',
    'LoomFormer is a dual-stream [Transformer](/methods/transformer) architecture built on loom attention, which lets the model dynamically rewire its circuits at every token. Each head interweaves vertical attention over the outputs of earlier heads, used to form its query, key and value, with the usual horizontal attention over tokens. Vertical attention is implemented efficiently as normalized and gated [linear attention](/methods/linear-attention) over a per-token matrix memory that stores the compressed head outputs and serves as a second residual stream, so control and content are split between the vector and matrix streams. In language modeling, LoomFormer matches Transformers trained with over 3x compute and recent residual-stream baselines ([Hyper-Connections](/methods/hyper-connections), [mHC](/methods/mhc), [MUDDFormer](/methods/muddformer) and AttnRes) trained with about 1.7-2.8x compute. Trained on 300B tokens with only 2% extra FLOPs, LoomPythia-2.8B achieves about 1.6x the average downstream gain of mHC-Pythia-2.8B over Pythia-2.8B and matches or surpasses Pythia-12B. It is the successor of [MUDDFormer](/methods/muddformer) from the same lab.',
    'LoomFormer, loom attention, LoomMHA, LoomPythia',
    (
        SELECT id
        FROM areas
        WHERE name IN ('Language', 'Natural Language Processing')
        ORDER BY CASE name WHEN 'Language' THEN 0 ELSE 1 END
        LIMIT 1
    ),
    2026,
    (
        SELECT id
        FROM papers
        WHERE arxiv_id = '2611.30634'
        ORDER BY is_latest_version DESC, id DESC
        LIMIT 1
    ),
    NULL,
    'Rewirable Circuits in Transformers with Loom Attention',
    'https://github.com/Caiyun-AI/LoomFormer',
    NULL,
    '[Rewirable Circuits in Transformers with Loom Attention](/paper/2611.30634)',
    'always',
    ARRAY['Loom Attention']
)
ON CONFLICT (slug) DO UPDATE
SET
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
    image_url = EXCLUDED.image_url,
    image_credit = EXCLUDED.image_credit,
    abstract_linking = EXCLUDED.abstract_linking,
    aliases = EXCLUDED.aliases,
    updated_at = CURRENT_TIMESTAMP;

INSERT INTO paper_methods (paper_id, method_id)
SELECT source_paper_id, id FROM methods
WHERE slug = 'loomformer' AND source_paper_id IS NOT NULL
ON CONFLICT (paper_id, method_id) DO NOTHING;

INSERT INTO paper_method_evidence (paper_id, method_id, evidence_type)
SELECT source_paper_id, id, 'source' FROM methods
WHERE slug = 'loomformer' AND source_paper_id IS NOT NULL
ON CONFLICT (paper_id, method_id, evidence_type) DO UPDATE SET
    last_seen_at = now();
