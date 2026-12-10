INSERT INTO conferences (
    name, slug, short_name, year, url,
    start_date, end_date, venue, location,
    description, image_credit, hf_url
)
VALUES (
    'EMNLP 2026',
    'emnlp-2026',
    'EMNLP',
    2026,
    'https://2026.emnlp.org/',
    '2026-10-24',
    '2026-10-29',
    'HUNGEXPO Budapest Congress & Exhibition Center',
    'Budapest, Hungary',
    'EMNLP (Conference on Empirical Methods in Natural Language Processing) is a flagship venue for empirical research in natural language processing and computational linguistics. Browse accepted main-conference papers from EMNLP 2026 in Budapest with code, tasks, evaluations, and Hugging Face artifacts where available.',
    '[EMNLP 2026](https://2026.emnlp.org/)',
    'https://huggingface.co/datasets/ai-conferences/EMNLP2026'
)
ON CONFLICT (slug) DO UPDATE SET
    name = EXCLUDED.name,
    short_name = EXCLUDED.short_name,
    year = EXCLUDED.year,
    url = EXCLUDED.url,
    start_date = EXCLUDED.start_date,
    end_date = EXCLUDED.end_date,
    venue = EXCLUDED.venue,
    location = EXCLUDED.location,
    description = EXCLUDED.description,
    image_credit = EXCLUDED.image_credit,
    hf_url = EXCLUDED.hf_url,
    updated_at = CURRENT_TIMESTAMP;
