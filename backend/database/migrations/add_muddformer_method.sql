-- Add MUDDFormer, introduced in arXiv 2502.12170.
-- Requested by the authors (Caiyun-AI/LoomFormer#1), who also asked for it as a
-- method tag on LoomFormer (arXiv 2611.30634), which compares against it as a baseline.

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
    'muddformer',
    'MUDDFormer',
    'MUDDFormer (Multiway Dynamic Dense Connections)',
    'MUDDFormer is a [Transformer](/methods/transformer) architecture built on MUltiway Dynamic Dense (MUDD) connections, which address the limitations of the standard [residual connection](/methods/residual-block) and improve cross-layer information flow. Unlike earlier dense connection approaches such as [DenseNet](/methods/densenet), whose connection weights are static and shared, MUDD generates connection weights dynamically from the hidden state at each sequence position, and does so separately for each decoupled input stream of a Transformer block (query, key, value and residual). The connections can be added to any Transformer at almost no cost. In language modeling, MUDDFormer matches Transformers trained with 1.8x-2.4x the compute; MUDDPythia-2.8B matches Pythia-6.9B in pretraining perplexity and downstream tasks and rivals Pythia-12B in five-shot settings, while adding only 0.23% parameters and 0.4% computation. Its successor [LoomFormer](/methods/loomformer) from the same lab replaces dense connections with loom attention over a matrix residual stream.',
    'MUDDFormer, MUDD, MUDD connections, MUDD connection, multiway dynamic dense connections, multiway dynamic dense connection, MUDDPythia',
    (
        SELECT id
        FROM areas
        WHERE name IN ('Language', 'Natural Language Processing')
        ORDER BY CASE name WHEN 'Language' THEN 0 ELSE 1 END
        LIMIT 1
    ),
    2025,
    (
        SELECT id
        FROM papers
        WHERE arxiv_id = '2502.12170'
        ORDER BY is_latest_version DESC, id DESC
        LIMIT 1
    ),
    NULL,
    'MUDDFormer: Breaking Residual Bottlenecks in Transformers via Multiway Dynamic Dense Connections',
    'https://github.com/Caiyun-AI/MUDDFormer',
    NULL,
    '[MUDDFormer: Breaking Residual Bottlenecks in Transformers via Multiway Dynamic Dense Connections](/paper/2502.12170)',
    'always',
    ARRAY['Multiway Dynamic Dense (MUDD) connections', 'MUDD connections']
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
WHERE slug = 'muddformer' AND source_paper_id IS NOT NULL
ON CONFLICT (paper_id, method_id) DO NOTHING;

INSERT INTO paper_method_evidence (paper_id, method_id, evidence_type)
SELECT source_paper_id, id, 'source' FROM methods
WHERE slug = 'muddformer' AND source_paper_id IS NOT NULL
ON CONFLICT (paper_id, method_id, evidence_type) DO UPDATE SET
    last_seen_at = now();

INSERT INTO paper_methods (paper_id, method_id)
SELECT p.id, m.id
FROM papers p
CROSS JOIN methods m
WHERE p.arxiv_id = '2611.30634' AND p.is_latest_version AND m.slug = 'muddformer'
ON CONFLICT (paper_id, method_id) DO NOTHING;

INSERT INTO paper_method_evidence (paper_id, method_id, evidence_type)
SELECT p.id, m.id, 'manual'
FROM papers p
CROSS JOIN methods m
WHERE p.arxiv_id = '2611.30634' AND p.is_latest_version AND m.slug = 'muddformer'
ON CONFLICT (paper_id, method_id, evidence_type) DO UPDATE SET
    last_seen_at = now();
