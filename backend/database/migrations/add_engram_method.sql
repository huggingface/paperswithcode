-- Add Engram, introduced in arXiv 2601.07372.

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
    'engram',
    'Engram',
    'Engram (Conditional Memory via Scalable Lookup)',
    'Engram is a conditional memory module for large language models that complements the conditional computation of [Mixture-of-Experts (MoE)](/methods/mixture-of-experts) with a second sparsity axis: static knowledge lookup. It modernizes classic N-gram embeddings: the suffix N-grams of the current token are hashed with multiple heads into large embedding tables, retrieved in O(1), and fused into the hidden state of a [Transformer](/methods/transformer) block through a context-aware gate and a short convolution. Because addressing is deterministic, the tables can be prefetched from host memory with negligible overhead. Framing the split of parameters between experts and memory as a sparsity allocation problem reveals a U-shaped scaling law; a 27B-parameter Engram model beats an iso-parameter, iso-FLOPs MoE baseline on knowledge (MMLU +3.4), reasoning (BBH +5.0), code and math (HumanEval +3.0) and long-context retrieval (Multi-Query NIAH 84.2 to 97.0).',
    'Engram, Engram module, conditional memory, N-gram embedding, Engram-27B',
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
        WHERE arxiv_id = '2601.07372'
        ORDER BY is_latest_version DESC, id DESC
        LIMIT 1
    ),
    NULL,
    'Conditional Memory via Scalable Lookup: A New Axis of Sparsity for Large Language Models',
    'https://github.com/deepseek-ai/Engram',
    NULL,
    '[Conditional Memory via Scalable Lookup: A New Axis of Sparsity for Large Language Models](/paper/2601.07372)',
    'judge',
    ARRAY[]::text[]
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
SELECT source_paper_id, id
FROM methods
WHERE slug = 'engram' AND source_paper_id IS NOT NULL
ON CONFLICT (paper_id, method_id) DO NOTHING;

INSERT INTO paper_method_evidence (paper_id, method_id, evidence_type)
SELECT source_paper_id, id, 'source'
FROM methods
WHERE slug = 'engram' AND source_paper_id IS NOT NULL
ON CONFLICT (paper_id, method_id, evidence_type) DO UPDATE SET
    last_seen_at = now();
