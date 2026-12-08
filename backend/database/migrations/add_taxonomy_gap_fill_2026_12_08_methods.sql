-- Chat lookup-miss taxonomy gap fill (2026-12-07/08 chat health audits): FiLM,
-- which production chat looked up with pwc_get_method and did not find.
--
-- The keyword "FiLM" is case-sensitive, so paper tagging does not match the
-- word "film". Abstract linking ignores case for names with inner capitals, so
-- "FiLM" would also catch "thin film" or "film grain"; abstract_linking is
-- therefore "judge". The hero image was imported separately with
-- import_entity_image.py; its credit is recorded below.

INSERT INTO methods (
    slug, name, full_name, description, keywords,
    area_id, introduced_year, source_paper_id, source_url, source_title,
    code_snippet_url, image_url, image_credit, abstract_linking, aliases
)
VALUES
(
    'film',
    'FiLM',
    'Feature-wise Linear Modulation (FiLM)',
    'Feature-wise Linear Modulation (FiLM) conditions a neural network on an external input by applying a per-feature affine transformation to its intermediate activations. A small generator network maps the conditioning input, such as a question, text embedding, class label or timestep, to a scale γ and shift β for every feature map, and each FiLM layer computes γ ⊙ x + β. Because it only rescales and shifts features, it is cheap, can be inserted into any architecture, and can amplify, suppress or invert individual features. The source paper used FiLM-conditioned residual blocks for visual question answering and halved the error of the previous state of the art on the CLEVR visual reasoning benchmark. It generalizes conditional [Batch Normalization](/methods/batch-normalization) and is closely related to adaptive instance and layer normalization; the same mechanism conditions diffusion and generative models on timesteps and classes, robot policies on language, and [Hypernetworks](/methods/hypernetwork)-style multi-task models.',
    'FiLM, feature-wise linear modulation, Feature-wise Linear Modulation, feature-wise linear modulation layer, FiLM layer, FiLM layers, FiLM conditioning, FiLM-conditioned',
    (SELECT id FROM areas WHERE name = 'General' LIMIT 1),
    2017,
    (SELECT id FROM papers WHERE arxiv_id = '1709.07871' ORDER BY is_latest_version DESC, id DESC LIMIT 1),
    NULL,
    'FiLM: Visual Reasoning with a General Conditioning Layer',
    'https://github.com/ethanjperez/film',
    NULL,
    '[FiLM: Visual Reasoning with a General Conditioning Layer](/paper/1709.07871)',
    'judge',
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
WHERE slug = 'film' AND source_paper_id IS NOT NULL
ON CONFLICT (paper_id, method_id) DO NOTHING;
