from __future__ import annotations

import io
from datetime import UTC, datetime
from types import SimpleNamespace

import fitz
import pytest
from PIL import Image, ImageDraw

from backend.models.database import Dataset, Paper
from backend.services.x_social import insight_cards as cards_module
from backend.services.x_social import insight_posts as insight_service
from backend.services.x_social import post_candidates as service
from backend.services.x_social.insight_cards import _first_page_hero
from backend.services.x_social.post_candidates import (
    Board,
    Candidate,
    classify_win,
    headline_placement,
    league_text,
    open_beats_closed_line,
    open_closed_facts,
    open_release_card_rows,
    open_release_score,
    open_release_text,
    open_sota_text,
    placement,
    plain_text,
    sota_score,
    subject_paper_id,
)
from backend.services.x_social.trending_posts import Row


ALL = set(range(100))


def board(rows, *, open_ids, lower=False):
    rows = [Row(eid, pid, model, value) for eid, pid, model, value in rows]
    rows.sort(key=lambda row: row.value, reverse=not lower)
    return Board(rows, lower, set(open_ids))


def test_classify_win_new_sota_beats_every_other_paper():
    b = board(
        [(1, 10, "Mine", 90.0), (2, 10, "Mine small", 80.0), (3, 20, "Prev", 85.0)],
        open_ids={1, 2, 3},
    )
    kind, mine, beaten = classify_win(b, 10, ALL)
    assert (kind, mine.model, beaten.model) == ("new_sota", "Mine", "Prev")


def test_classify_win_lower_is_better():
    b = board([(1, 10, "Mine", 4.7), (2, 20, "Prev", 5.2)], open_ids={1, 2}, lower=True)
    assert classify_win(b, 10, ALL)[0] == "new_sota"
    assert classify_win(b, 20, ALL) is None


def test_classify_win_open_sota_needs_a_closed_leader():
    b = board(
        [
            (1, 30, "Closed", 95.0),
            (2, 10, "Mine", 90.0),
            (3, 20, "Open prev", 88.0),
            (4, 40, "Closed 2", 89.0),
        ],
        open_ids={2, 3},
    )
    kind, mine, beaten = classify_win(b, 10, ALL)
    assert (kind, mine.model, beaten.model) == ("open_sota", "Mine", "Open prev")

    all_open = board(
        [(1, 30, "Open lead", 95.0), (2, 10, "Mine", 90.0), (3, 20, "Prev", 88.0)],
        open_ids={1, 2, 3},
    )
    assert classify_win(all_open, 10, ALL) is None


def test_classify_win_rejects_closed_or_beaten_entries():
    b = board(
        [(1, 30, "Closed", 95.0), (2, 10, "Mine", 90.0), (3, 20, "Open", 91.0)],
        open_ids={3},
    )
    assert classify_win(b, 10, ALL) is None
    b.open_ids = {2, 3}
    assert classify_win(b, 10, ALL) is None
    assert classify_win(board([(1, 10, "Only", 1.0)], open_ids={1}), 10, ALL) is None


def test_open_sota_text_names_both_comparisons():
    text = open_sota_text(
        {
            "model": "Qwen4",
            "benchmark": "GPQA",
            "value": "80",
            "metric": "Accuracy",
            "previous_best_open_model": "DeepSeek V4",
            "previous_best_open_value": "78",
            "overall_leader": "GPT-6",
            "overall_leader_value": "88",
        },
        "@Alibaba_Qwen",
    )
    assert "best open model on GPQA (80 Accuracy)" in text
    assert "DeepSeek V4 at 78" in text
    assert "GPT-6, scores 88" in text
    assert text.endswith("Congrats @Alibaba_Qwen!")


def test_plain_text_strips_markdown_links():
    assert (
        plain_text(" A [VLA model](/methods/vla) with [MoE](/methods/moe). ")
        == "A VLA model with MoE."
    )


def test_league_text_handles_ties():
    assert league_text(["Google"], 28, 1166).startswith(
        "Google holds first place on 28 of 1166"
    )
    assert league_text(["Google", "StepFun"], 28, 1166).startswith(
        "Google and StepFun each hold first place on 28 of 1166"
    )


def test_gather_adds_roundups_only_early_in_the_period(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "leaderboard_wins", lambda db, now, skip: [])
    monkeypatch.setattr(service, "open_releases", lambda db, now: [])
    monkeypatch.setattr(service, "trending_papers", lambda db, now: [])
    monkeypatch.setattr(service, "lab_league", lambda db, now: None)
    monkeypatch.setattr(service, "concepts", lambda db, now: [])
    monkeypatch.setattr(
        service,
        "_roundup",
        lambda db, period, now: calls.append(period)
        or Candidate(f"top_papers_{period}", "k", "d", "l"),
    )
    kinds = [c.kind for c in service.gather(None, now=datetime(2026, 6, 1, tzinfo=UTC))]
    assert kinds == ["top_papers_month", "top_papers_week"]
    calls.clear()
    assert service.gather(None, now=datetime(2026, 6, 11, tzinfo=UTC)) == []
    assert calls == []


def test_gather_passes_rejected_subjects_to_leaderboard_wins(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        service, "leaderboard_wins", lambda db, now, skip: seen.update(skip=skip) or []
    )
    for name in ("open_releases", "trending_papers", "concepts"):
        monkeypatch.setattr(service, name, lambda db, now: [])
    monkeypatch.setattr(service, "lab_league", lambda db, now: None)
    skip = frozenset({"open:12:Accuracy:34"})
    service.gather(None, now=datetime(2026, 6, 11, tzinfo=UTC), skip=skip)
    assert seen["skip"] == skip


@pytest.mark.parametrize(
    ("name", "competitor"),
    [
        ("Artificial Analysis Intelligence Index", True),
        ("AutomationBench-AA", True),
        ("Harvey LAB-AA (v1.1)", True),
        ("AA-LCR", True),
        ("CritPt v2", True),
        ("LongBench v2", False),
        ("AIME 2026", False),
        ("AAAI benchmark", False),
    ],
)
def test_competitor_board(name, competitor):
    assert service.competitor_board(Dataset(name=name)) is competitor


def _rows(models, values):
    return [
        (i, i, model, value) for i, (model, value) in enumerate(zip(models, values))
    ]


@pytest.mark.parametrize(
    ("name", "models", "values", "lower", "reason"),
    [
        (
            "OfficeQA Pro",
            ["Sage S2.1 Flash", "Claude Opus 5.5", "x"],
            [72.9, 70, 60],
            False,
            None,
        ),
        (
            "TempCompass (MCQ)",
            ["MetaEncoder v1", "STEER-4B", "y"],
            [79.9, 79, 70],
            False,
            "small_without_frontier",
        ),
        (
            "Sintel",
            [f"m{i}" for i in range(14)],
            [0.03 + i / 100 for i in range(14)],
            True,
            None,
        ),
        (
            "Open TTS Leaderboard",
            [f"m{i}" for i in range(25)],
            [i / 10 for i in range(25)],
            True,
            None,
        ),
        (
            "BBH",
            ["GPT-4o", *[f"m{i}" for i in range(30)]],
            [94.7, *range(30)],
            False,
            "legacy",
        ),
        (
            "ARC-C",
            ["GPT-4o", *[f"m{i}" for i in range(30)]],
            [90, *range(30)],
            False,
            "legacy",
        ),
        (
            "ARC-AGI-3",
            ["GPT-6", *[f"m{i}" for i in range(30)]],
            [40, *range(30)],
            False,
            None,
        ),
        (
            "LIBERO-Goal",
            [f"m{i}" for i in range(30)],
            [100, *range(29)],
            False,
            "saturated",
        ),
        (
            "Odd WER board",
            [f"m{i}" for i in range(30)],
            [98, *range(99, 128)],
            True,
            None,
        ),
        ("AutomationBench-AA", ["GPT-6", "z"], [50, 40], False, "competitor"),
    ],
)
def test_unpostable_board(name, models, values, lower, reason):
    rows = _rows(models, values)
    result = service.unpostable_board(
        Dataset(name=name), board(rows, open_ids=[], lower=lower)
    )
    assert result == reason


class FakeDb:
    def __init__(self):
        self.added = []

    def add(self, row):
        self.added.append(row)

    def commit(self):
        pass


def test_record_validates_kind_and_post_id():
    db = FakeDb()
    row = service.record(db, kind="concept", subject_key="mid-training", post_id="123")
    assert (row.kind, row.subject_key, row.post_id) == (
        "concept",
        "mid-training",
        "123",
    )
    with pytest.raises(ValueError):
        service.record(db, kind="trending_task", subject_key="x", post_id="1")
    with pytest.raises(ValueError):
        service.record(db, kind="concept", subject_key="x", post_id="https://x.com/1")
    assert len(db.added) == 1


def test_classify_win_ignores_an_old_lead_when_another_result_is_new():
    b = board(
        [(1, 10, "Old best", 90.0), (2, 10, "New small", 70.0), (3, 20, "Prev", 85.0)],
        open_ids={1, 2, 3},
    )
    assert classify_win(b, 10, {2}) is None
    assert classify_win(b, 10, {1})[0] == "new_sota"


def test_open_closed_facts_names_the_best_of_each():
    b = board(
        [(1, 10, "GPT-6", 90.0), (2, 20, "Qwen4", 88.0), (3, 30, "Llama 5", 80.0)],
        open_ids={2, 3},
    )
    facts = open_closed_facts(b, b.rows[1])
    assert facts == {
        "best_open_model": "Qwen4",
        "best_open_value": "88",
        "best_closed_model": "GPT-6",
        "best_closed_value": "90",
    }
    only_open = board([(2, 20, "Qwen4", 88.0)], open_ids={2})
    assert "best_closed_model" not in open_closed_facts(only_open, only_open.rows[0])


def test_sota_score_ranks_open_weights_stories_first():
    open_win = sota_score("new_sota", 10, model_is_open=True, beats_closed=True)
    open_best = sota_score("open_sota", 10, model_is_open=True, beats_closed=False)
    closed_win = sota_score("new_sota", 10, model_is_open=False, beats_closed=True)
    assert open_win > open_best > closed_win
    assert (
        sota_score("new_sota", 10, model_is_open=True, beats_closed=False) == closed_win
    )


def test_open_beats_closed_line():
    line = open_beats_closed_line(
        {"best_closed_model": "GPT-6", "best_closed_value": "90"}
    )
    assert line == "Open weights, ahead of the best closed model, GPT-6 (90)."


def test_placement_counts_open_papers_ahead_and_the_best_closed():
    b = board(
        [
            (1, 10, "GPT-6", 90.0),
            (2, 20, "Qwen4", 88.0),
            (3, 30, "Mine 72B", 86.0),
            (4, 30, "Mine 7B", 70.0),
            (5, 40, "Llama 5", 80.0),
        ],
        open_ids={2, 3, 4, 5},
    )
    place = placement(b, 30)
    assert place["model"] == "Mine 72B"
    assert place["open_rank"] == 2
    assert place["overall_rank"] == 3
    assert place["best_closed_model"] == "GPT-6"
    assert place["ahead_of_best_closed"] is False
    assert placement(b, 10) is None
    assert placement(b, 30, eligible={4})["model"] == "Mine 7B"


def test_placement_open_winner_beats_closed():
    b = board([(1, 10, "GPT-6", 80.0), (2, 20, "Qwen4", 88.0)], open_ids={2})
    place = placement(b, 20)
    assert place["open_rank"] == 1 and place["ahead_of_best_closed"] is True


def test_open_release_score_counts_only_top_three_open_placements():
    assert open_release_score([{"open_rank": 7, "entries": 300}]) == 0.0
    assert open_release_score([{"open_rank": 2, "entries": 50}]) == 15.0
    assert (
        open_release_score(
            [{"open_rank": 1, "entries": 20}, {"open_rank": 3, "entries": 10}]
        )
        == 23.0
    )


def test_headline_placement_matches_the_draft_lead():
    third = {"benchmark": "SciCode", "open_rank": 3, "ahead_of_best_closed": False}
    beats = {
        "benchmark": "AutomationBench",
        "open_rank": 4,
        "ahead_of_best_closed": True,
    }
    first = {"benchmark": "HLE", "open_rank": 1, "ahead_of_best_closed": False}
    assert headline_placement([third, beats]) is beats
    assert headline_placement([first, third, beats]) is first
    assert headline_placement([third]) is third


def test_open_release_card_rows_keep_the_model_and_best_closed():
    b = board(
        [(i, i, f"Open {i}", 100 - i) for i in range(1, 9)]
        + [(9, 9, "Closed", 50), (10, 10, "Closed later", 40)],
        open_ids=set(range(1, 9)),
    )
    mine = b.rows[6]
    rows = open_release_card_rows(b, mine)
    assert [row.model for row in rows] == [
        "Open 1",
        "Open 2",
        "Open 3",
        "Open 4",
        "Open 7",
        "Closed",
    ]


def test_open_release_text():
    text = open_release_text(
        {
            "model": "Qwen4-72B",
            "parameters_b": 72.0,
            "placements": [
                {
                    "benchmark": "GPQA",
                    "open_rank": 1,
                    "value": "88",
                    "ahead_of_best_closed": True,
                    "best_closed_model": "GPT-6",
                    "best_closed_value": "87",
                },
                {"benchmark": "GPQA", "open_rank": 1},
                {"benchmark": "MMLU", "open_rank": 2},
            ],
        },
        "@Alibaba_Qwen",
    )
    assert text.startswith("New open-weights model: Qwen4-72B, 72.0B.")
    assert "Best open model on GPQA." in text
    assert "beats every closed model, 88 to GPT-6's 87." in text
    assert text.endswith("Congrats @Alibaba_Qwen!")


def test_subject_paper_id_reads_every_key_shape():
    assert subject_paper_id("131917") == 131917
    assert subject_paper_id("625:Accuracy:131917") == 131917
    assert subject_paper_id("open:625:Accuracy:131917") == 131917
    assert subject_paper_id("task:12:625:Accuracy:131917") == 131917
    assert subject_paper_id("2026-W46") is None


def test_best_per_paper_keeps_each_papers_top_win():
    def item(paper_id, score):
        return (
            service.Candidate(
                "new_sota", f"{score}:{paper_id}", "", "", {}, b"", score=score
            ),
            Paper(id=paper_id),
        )

    found = [item(1, 9), item(2, 30), item(1, 12), item(3, 5), item(2, 8)]
    kept = service.best_per_paper(found)
    assert [(paper.id, c.score) for c, paper in kept] == [(2, 30), (1, 12), (3, 5)]


def _pdf(title: str) -> bytes:
    with fitz.open() as document:
        page = document.new_page()
        page.insert_text((72, 90), title, fontsize=20)
        page.insert_text((72, 130), "Ada Lovelace, Alan Turing", fontsize=10)
        page.insert_text((72, 170), "Abstract. We study a thing.", fontsize=10)
        page.insert_text((72, 260), "1", fontsize=12)
        page.insert_text((72, 275), "Introduction", fontsize=12)
        page.insert_text((72, 290), "Body text that should be faded.", fontsize=10)
        return document.tobytes()


def _roundup_db(papers):
    return SimpleNamespace(scalars=lambda query: iter(papers))


def test_roundup_lists_only_papers_with_a_pdf_card(monkeypatch):
    papers = [
        Paper(id=i, source="arxiv", arxiv_id=f"2611.0000{i}", title=f"Paper {i}")
        for i in range(1, 9)
    ]
    papers[0].source = "external"
    fetched = []

    def fetch(paper):
        fetched.append(paper.id)
        if paper.id == 1:
            return Image.new("RGB", (1200, 630), (20, 20, 20))
        if paper.id == 3:
            raise ValueError("arXiv PDF is too large")
        if paper.id == 4:
            return b"not a pdf"
        return _pdf(paper.title)

    monkeypatch.setattr(insight_service, "recently_posted", lambda *a, **k: False)
    candidate = service._roundup(
        _roundup_db(papers),
        "week",
        datetime(2026, 11, 30, 8, tzinfo=UTC),
        fetch_pdf=fetch,
    )

    assert fetched == [1, 2, 3, 4, 5, 6, 7, 8]
    assert candidate.facts["papers"] == [f"Paper {i}" for i in (2, 5, 6, 7, 8)]
    listed = len(candidate.facts["paper_ids"])
    assert len(candidate.extra_images) == listed - 1
    assert Image.open(io.BytesIO(candidate.image)).size == (1600, 2400)


def test_roundup_needs_three_papers_with_a_pdf_card(monkeypatch):
    papers = [
        Paper(id=i, source="arxiv", arxiv_id=f"2611.0000{i}", title=f"Paper {i}")
        for i in range(1, 5)
    ]

    def fetch(paper):
        if paper.id <= 2:
            raise ValueError("no PDF")
        return _pdf(paper.title)

    monkeypatch.setattr(insight_service, "recently_posted", lambda *a, **k: False)
    now = datetime(2026, 11, 30, 8, tzinfo=UTC)
    assert service._roundup(_roundup_db(papers), "week", now, fetch_pdf=fetch) is None


def test_paper_page_card_needs_a_pdf_or_page_artwork():
    external = Paper(id=1, source="external", source_url="https://x.test", title="Ext")

    def missing(paper):
        raise ValueError("no page")

    assert service.paper_page_card(external, fetch_pdf=missing) is None
    card = service.paper_page_card(
        external,
        fetch_pdf=lambda p: Image.new("RGB", (1200, 630), (20, 20, 20)),
    )
    assert Image.open(io.BytesIO(card)).size == (1600, 2400)


def test_paper_page_source_prefers_an_archived_pdf_then_page_artwork(monkeypatch):
    external = Paper(
        id=7, source="external", source_url="https://x.test/news", title="Ext"
    )
    monkeypatch.setattr(
        service, "stream_external_paper_pdf", lambda *a, **k: (iter([b"%PDF-1"]), 6)
    )
    assert service.paper_page_source(external) == b"%PDF-1"

    def not_archived(*args, **kwargs):
        raise ValueError("Paper PDF was not found")

    art = Image.new("RGB", (1200, 630))

    async def artwork(url):
        return art

    monkeypatch.setattr(service, "stream_external_paper_pdf", not_archived)
    monkeypatch.setattr(service, "fetch_page_artwork", artwork)
    assert service.paper_page_source(external) is art

    async def no_artwork(url):
        return None

    monkeypatch.setattr(service, "fetch_page_artwork", no_artwork)
    with pytest.raises(ValueError, match="no PDF or page artwork"):
        service.paper_page_source(external)


def test_paper_page_card_renders_and_tolerates_a_bad_pdf():
    paper = Paper(id=2, source="arxiv", arxiv_id="2611.00002", title="Two", tldr="T.")
    card = service.paper_page_card(paper, fetch_pdf=lambda p: _pdf(p.title))
    assert card.startswith(b"\x89PNG")
    broken = service.paper_page_card(paper, fetch_pdf=lambda p: b"not a pdf")
    assert broken is None


def test_page_hero_fills_the_width_and_cuts_a_long_page_at_the_height():
    hero = _first_page_hero(_pdf("Title"), 1000, 150)
    assert hero.size == (1000, 150)
    assert hero.getpixel((500, 149)) == (255, 255, 255)


def test_page_hero_ends_with_a_short_page():
    hero = _first_page_hero(_pdf("Title"), 1000, 5000)
    assert hero.width == 1000
    assert 200 < hero.height < 400


def test_pdf_page_card_skips_a_pdf_with_no_pages(monkeypatch):
    empty = fitz.open
    monkeypatch.setattr(cards_module.fitz, "open", lambda **kwargs: empty())
    paper = Paper(id=1, source="arxiv", arxiv_id="2611.00001", title="P", tldr="T.")
    assert service.pdf_page_card(paper, fetch_pdf=lambda p: b"%PDF-") is None
    with pytest.raises(ValueError, match="no pages"):
        _first_page_hero(b"%PDF-", 100, 100)


def test_pdf_page_card_skips_page_artwork():
    paper = Paper(id=1, source="external", source_url="https://x.test", title="P")
    art = Image.new("RGB", (1200, 630))
    assert service.pdf_page_card(paper, fetch_pdf=lambda p: art) is None


def test_artwork_hero_shows_transparent_artwork_on_white():
    art = Image.new("RGBA", (400, 200), (0, 0, 0, 0))
    hero = cards_module._artwork_hero(art, "", 500, 400)
    assert hero.getpixel((250, 200)) == (255, 255, 255)


def test_artwork_hero_sets_flat_artwork_on_its_backdrop_colour():
    art = Image.new("RGB", (600, 300), (10, 10, 10))
    ImageDraw.Draw(art).rectangle((280, 130, 320, 170), fill=(255, 128, 0))
    hero = cards_module._artwork_hero(art, "Release", 500, 800)
    assert hero.getpixel((2, 2)) == (10, 10, 10)
    assert hero.getpixel((2, 798)) == (10, 10, 10)
    assert any(r > 200 and b < 50 for r, _, b in hero.getdata())


def test_artwork_hero_keeps_dark_blue_artwork_on_black():
    art = Image.new("RGB", (600, 300), (0, 0, 0))
    ImageDraw.Draw(art).rectangle((200, 100, 400, 200), fill=(0, 0, 90))
    hero = cards_module._artwork_hero(art, "", 500, 800)
    assert any(b > 80 for _, _, b in hero.getdata())


def test_fitted_title_shrinks_a_long_title_instead_of_cutting_it():
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    title = (
        "An updated Clairic and Clairic-flash are now open-weight, "
        "from the new Workers AI Superintelligence team"
    )
    title_font, lines = cards_module._fitted_title(probe, title, 1324, 137, 4)
    assert title_font.size < 137
    assert len(lines) <= 4
    assert " ".join(lines) == title


def test_fitted_title_keeps_a_short_title_at_full_size():
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    title_font, lines = cards_module._fitted_title(probe, "Gemini 4 Neon", 1324, 137, 4)
    assert title_font.size == 137
    assert lines == ["Gemini 4 Neon"]


def test_artwork_hero_enlarges_a_small_logo_on_white():
    art = Image.new("RGB", (1200, 630), (255, 255, 255))
    ImageDraw.Draw(art).rectangle((580, 295, 620, 335), fill=(0, 0, 0))
    hero = cards_module._artwork_hero(art, "", 1000, 1000).convert("L")
    dark = hero.point(lambda value: 255 if value < 128 else 0).getbbox()
    assert dark[2] - dark[0] > 55


def test_artwork_hero_fills_a_photo_backdrop_with_the_photo():
    art = Image.linear_gradient("L").convert("RGB").resize((800, 400))
    hero = cards_module._artwork_hero(art, "Release", 500, 900)
    assert hero.getpixel((2, 898)) != (255, 255, 255)


def test_page_hero_keeps_a_logo_drawn_above_the_title():
    with fitz.open() as document:
        page = document.new_page()
        page.draw_rect(fitz.Rect(72, 30, 200, 60), color=(0, 0, 0), fill=(0, 0, 0))
        page.insert_text((72, 90), "Title", fontsize=20)
        page.insert_text((72, 130), "Ada Lovelace, Alan Turing", fontsize=10)
        pdf = document.tobytes()
    hero = _first_page_hero(pdf, 1000, 5000)
    assert hero.convert("L").crop((0, 0, 1000, 40)).getextrema()[0] < 50


def test_paper_page_card_has_only_the_page_and_the_footer():
    card = Image.open(io.BytesIO(cards_module.render_paper_page_card(_pdf("Title"))))
    assert card.size == (1600, 2400)
    assert card.getpixel((800, 10)) == (255, 255, 255)
    assert card.getpixel((10, 2390)) != (255, 255, 255)
