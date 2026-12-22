INSERT INTO methods (
    slug, name, full_name, description, keywords,
    area_id, introduced_year, source_paper_id, source_url, source_title,
    code_snippet_url, image_url, image_credit, abstract_linking, aliases
)
VALUES (
    'crossrpo',
    'CrossRPO',
    'Cross-Input Relative Policy Optimization (CrossRPO)',
    'Cross-Input Relative Policy Optimization (CrossRPO) is a reinforcement learning method that trains agents on contrast sets: one question asked about K versions of an input that differ only in a small region holding the evidence and have different correct answers, so a guess from priors can solve at most one version. It maximizes the per-version accuracy plus a joint term λ∏p_v for solving the whole set. Like [GRPO](/methods/grpo), it samples a group of rollouts per input, but it keeps one group per version with a leave-one-out baseline and multiplies each advantage by 1 + λw_v, where the cross-input weight w_v is the product of the empirical accuracies on the other versions; advantages are then divided by one root-mean-square scale for the whole batch so the weight is not cancelled. The update is an unbiased estimate of the objective''s gradient and provably does not reinforce a set answered from common sense. Training Qwen3.5-9B with CrossRPO on about 3,600 items gives ViRA-9B, which reaches 63.3% set accuracy on [ViRA-Bench](/benchmark/vira-bench) at the maximum resolution against 59.3% for GRPO; the paper also applies it to text contrast sets.',
    'CrossRPO, Cross-RPO, cross-input relative policy optimization, cross-input relative policy optimisation',
    (SELECT id FROM areas WHERE name = 'General' LIMIT 1),
    2026,
    (SELECT id FROM papers WHERE arxiv_id = '2611.21605'
     ORDER BY is_latest_version DESC, id DESC LIMIT 1),
    NULL,
    'ViRA: Toward Ultra-High-Resolution Visual Agents via Cross-Input Relative Policy Optimization',
    'https://github.com/huawei-lin/ViRA/blob/main/vira/train/crossrpo.py',
    NULL,
    '[ViRA: Toward Ultra-High-Resolution Visual Agents via Cross-Input Relative Policy Optimization](/paper/2611.21605)',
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
WHERE slug = 'crossrpo' AND source_paper_id IS NOT NULL
ON CONFLICT (paper_id, method_id) DO NOTHING;
