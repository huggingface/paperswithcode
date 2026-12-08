-- Context Language Models (CLMs) and Suffix Cache Reuse (SCR).
-- Taxonomy source: arXiv 2609.37725, requested by the authors in
-- facebookresearch/context-language-models#2.

INSERT INTO methods (
    slug, name, full_name, description, keywords,
    area_id, introduced_year, source_paper_id, source_url, source_title,
    code_snippet_url, image_url, image_credit, abstract_linking, aliases
)
VALUES
(
    'context-language-model',
    'Context Language Model',
    'Context Language Model (CLM)',
    'Context Language Models (CLMs) are language models that natively manage their own context. The context is exposed to the model as a file that it can edit without restriction, so the model itself decides what to keep, rewrite, summarize, or drop as a long task unfolds, instead of relying on a fixed external harness policy such as truncation or summarization ([Context engineering](/methods/context-engineering)). The same view extends to multi-agent systems, where each agent''s context is another file. CLMs can be built zero-shot from existing models, steered with natural-language context-management skills, or trained with online reinforcement learning; the source paper reports 11.4% higher accuracy with 21.5% fewer FLOPs on BrowseComp-Plus than prior context-management strategies. [Suffix Cache Reuse](/methods/suffix-cache-reuse) was co-designed to serve CLMs efficiently.',
    'context language model, context language models, CLM, CLMs, self-managed context, context as a file',
    (SELECT id FROM areas WHERE name IN ('Language', 'Natural Language Processing')
     ORDER BY CASE name WHEN 'Language' THEN 0 ELSE 1 END LIMIT 1),
    2026,
    (SELECT id FROM papers WHERE arxiv_id = '2609.37725'
     ORDER BY is_latest_version DESC, id DESC LIMIT 1),
    NULL,
    'Context Language Models',
    'https://github.com/facebookresearch/context-language-models',
    NULL,
    '[Context Language Models](/paper/2609.37725)',
    'judge',
    ARRAY['Context Language Models (CLMs)']::text[]
),
(
    'suffix-cache-reuse',
    'Suffix Cache Reuse',
    'Suffix Cache Reuse (SCR)',
    'Suffix Cache Reuse (SCR) is a serving technique for models that edit their own context, such as [Context Language Models](/methods/context-language-model). Standard prefix caching reuses the [key-value cache](/methods/key-value-cache) only up to the first edited token, so an edit in the middle of the context forces the whole suffix to be re-prefilled. SCR keeps the cached states of every surviving token, including those after the edit, and prefills only the newly inserted or appended tokens; the surviving suffix keeps slightly stale states that still encode the old prefix. The source paper reports 35% less server-side compute than standard SGLang serving at matched task performance.',
    'suffix cache reuse, SCR, suffix KV cache reuse, suffix caching',
    (SELECT id FROM areas WHERE name IN ('Language', 'Natural Language Processing')
     ORDER BY CASE name WHEN 'Language' THEN 0 ELSE 1 END LIMIT 1),
    2026,
    (SELECT id FROM papers WHERE arxiv_id = '2609.37725'
     ORDER BY is_latest_version DESC, id DESC LIMIT 1),
    NULL,
    'Context Language Models',
    'https://github.com/facebookresearch/context-language-models',
    NULL,
    '[Context Language Models](/paper/2609.37725)',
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
    image_url = EXCLUDED.image_url,
    image_credit = EXCLUDED.image_credit,
    abstract_linking = EXCLUDED.abstract_linking,
    aliases = EXCLUDED.aliases,
    updated_at = CURRENT_TIMESTAMP;

INSERT INTO paper_methods (paper_id, method_id)
SELECT source_paper_id, id FROM methods
WHERE slug IN ('context-language-model', 'suffix-cache-reuse')
  AND source_paper_id IS NOT NULL
ON CONFLICT (paper_id, method_id) DO NOTHING;
