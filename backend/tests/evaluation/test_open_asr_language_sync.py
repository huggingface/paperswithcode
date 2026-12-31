"""Parser and engine tests for the per-language Open ASR boards."""

import pytest

from backend.models.database import Evaluation, ModelReleaseSignal, Paper, PaperTask
from backend.services.leaderboard_sync import open_asr_language as lang
from backend.services.leaderboard_sync.engine import LiveLeaderboardSyncService
from backend.services.leaderboard_sync.open_asr_board import (
    ENGLISH_BOARD,
    LANGUAGE_BOARDS_BY_SLUG,
    _run_board,
    language_resolver,
)
from backend.services.leaderboard_sync.open_asr import (
    SPACE_APP_URL,
    SPACE_SOURCE_URL,
    OpenAsrEntry,
)
from backend.tests.evaluation.live_board_db import DATASET_ID, legacy_row
from backend.tests.evaluation.model_evidence import add_release_evidence
from backend.tests.evaluation.test_open_asr_sync import (
    DISTIL,
    HEAD,
    _legacy,
    _session,
    _sync,
)

HINDI = "🇮🇳 Hindi"
HINDI_SLUG = "open-asr-leaderboard-hindi"
GERMAN_SLUG = "open-asr-leaderboard-german"
HINDI_ID = DATASET_ID + 1
GERMAN_ID = DATASET_ID + 2


def _cell(href: str, model_id: str) -> str:
    return f'<a target="_blank" href="{href}" style="x">{model_id}</a>'


def _table(label: str = HINDI):
    return {
        "headers": ["Rank", "Model", "Average WER ⬇️", "RTFx ⬆️️", label],
        "data": [
            [1, _cell("https://vendor.ai/docs", "vendor/api-1"), 6.5, None, 6.5],
            [
                2,
                _cell("https://huggingface.co/org/model-a", "org/model-a"),
                9.6,
                120.0,
                9.6,
            ],
            [
                3,
                _cell("https://huggingface.co/org/card-only", "org/card-only"),
                12.0,
                80.0,
                12.0,
            ],
        ],
    }


def test_parse_language_table_reads_links_and_optional_rtfx():
    entries = lang.parse_language_table({"value": _table()}, label=HINDI)

    assert entries[0] == OpenAsrEntry("vendor/api-1", 1, 6.5, None, False)
    assert entries[1] == OpenAsrEntry("org/model-a", 2, 9.6, 120.0, True)


def test_parse_language_table_accepts_error_rate_column_and_badges():
    table = _table()
    table["headers"][2] = "Average ER ⬇️"
    table["data"][1][1] += ' <span title="Open weights">🤗</span>'

    entries = lang.parse_language_table({"value": table}, label=HINDI)

    assert entries[1] == OpenAsrEntry("org/model-a", 2, 9.6, 120.0, True)


def test_parse_language_table_rejects_gaps_and_missing_columns():
    table = _table()
    table["data"][2][0] = 4
    with pytest.raises(ValueError, match="contiguous"):
        lang.parse_language_table(table, label=HINDI)
    with pytest.raises(ValueError, match="missing required columns"):
        lang.parse_language_table(_table("🇫🇷 French"), label=HINDI)


def test_fetch_requests_each_language_average_view():
    calls = []

    class FakeClient:
        def __init__(self, url, *, verbose):
            assert (url, verbose) == (SPACE_APP_URL, False)

        def predict(self, **kwargs):
            calls.append(kwargs)
            return {"value": _table(kwargs["selected"][0])}

    boards = lang.fetch_open_asr_language_leaderboards(FakeClient)

    assert set(boards) == {
        lang.language_dataset_slug(label) for label in lang.LANGUAGE_BOARDS
    }
    assert calls[0] == {
        "version_id": "latest",
        "search_query": "",
        "show_proprietary": [
            "Show proprietary (API) models",
            "Show (known) ensemble models",
            "Show single language models",
        ],
        "selected": ["🇩🇪 German", "RTFx ⬆️️"],
        "api_name": "/_render_multilingual_combined",
    }


def test_fetch_sends_the_spaces_renamed_french_choice():
    space_choices = {
        "🇨🇳 Chinese",
        "🇩🇪 German",
        "🇫🇷 French*",
        "🇮🇹 Italian",
        "🇪🇸 Spanish",
        "🇵🇹 Portuguese",
        "🇮🇳 Hindi",
        "🇳🇱 Dutch",
        "🇦🇲 Armenian",
        "🇵🇰 Urdu",
        "🇻🇳 Vietnamese",
    }

    class FakeClient:
        def __init__(self, url, *, verbose):
            pass

        def predict(self, **kwargs):
            choice = kwargs["selected"][0]
            if choice not in space_choices:
                raise ValueError(f"{choice!r} is not in the list of choices")
            return {"value": _table(choice)}

    boards = lang.fetch_open_asr_language_leaderboards(FakeClient)

    assert "open-asr-leaderboard-french" in boards
    assert [entry.model_id for entry in boards["open-asr-leaderboard-french"]] == [
        "vendor/api-1",
        "org/model-a",
        "org/card-only",
    ]


def test_fetch_languages_builds_one_board_per_language(monkeypatch):
    from backend.services.leaderboard_sync import open_asr_board

    parsed = lang.parse_language_table(_table(), label=HINDI)
    monkeypatch.setattr(
        open_asr_board,
        "fetch_open_asr_language_leaderboards",
        lambda: {HINDI_SLUG: parsed, GERMAN_SLUG: parsed},
    )

    runs = open_asr_board.fetch_languages()

    assert [board.dataset_slug for board, _ in runs] == [HINDI_SLUG, GERMAN_SLUG]
    for board, entries in runs:
        assert board.resolve is language_resolver
        assert [entry.upstream_id for entry in entries] == [
            "vendor/api-1",
            "org/model-a",
            "org/card-only",
        ]


def _language_session():
    session = _session(
        {3: "https://huggingface.co/org/card-only"},
        LANGUAGE_BOARDS_BY_SLUG[HINDI_SLUG],
        LANGUAGE_BOARDS_BY_SLUG[GERMAN_SLUG],
    )
    session.get(Paper, 3).title = "Card only"
    for paper_id, model_id in ((1, "Org/Model-A (fast-gpu-asr)"), (3, "org/card-only")):
        session.add(
            _legacy(
                paper_id,
                model_id,
                model_name=model_id.split("/")[1],
                is_open=True,
                hf_model_url=f"https://huggingface.co/{model_id.split(' ')[0]}",
                num_parameters=600_000_000,
            )
        )
    session.commit()
    return session


def _sync_language(session, slug: str, entries: list[OpenAsrEntry]):
    board, published = _run_board(
        LANGUAGE_BOARDS_BY_SLUG[slug], entries, language_resolver, reviewed=False
    )
    return LiveLeaderboardSyncService(session, board).sync(published)


def _language_rows(session, dataset_id: int) -> dict[str, Evaluation]:
    return {
        row.model_name: row
        for row in session.query(Evaluation).filter(Evaluation.dataset_id == dataset_id)
    }


def test_language_board_reuses_english_papers_and_revises_legacy_rows():
    session = _language_session()
    session.add_all(
        [
            legacy_row(
                ENGLISH_BOARD,
                1,
                "org/model-a",
                id=55,
                dataset_id=HINDI_ID,
                metrics={"WER": 11.0},
                methodology=(
                    f"{HEAD} Upstream model org/model-a; rank 2; Hindi average WER; "
                    "fetched x."
                ),
            ),
            legacy_row(
                ENGLISH_BOARD,
                1,
                "gone",
                dataset_id=HINDI_ID,
                metrics={"WER": 50.0},
                methodology=f"{HEAD} Upstream model org/gone; rank 9;",
            ),
        ]
    )
    session.commit()
    entries = lang.parse_language_table(_table(), label=HINDI)

    first = _sync_language(session, HINDI_SLUG, entries)
    second = _sync_language(session, HINDI_SLUG, entries)

    assert (first.created, first.changed, first.deleted) == (0, 1, ["gone"])
    assert first.unreviewed == ["api-1"]
    assert first.not_paper_backed == ["card-only"]
    assert (second.created, second.changed, second.deleted) == (0, 0, [])
    row = session.query(Evaluation).filter(Evaluation.dataset_id == HINDI_ID).one()
    assert (row.id, row.paper_id, row.model_name) == (55, 1, "model-a")
    assert row.metrics == {"WER": 9.6, "RTFx": 120.0}
    assert row.source_url == SPACE_SOURCE_URL
    assert row.best_rank == 1
    assert "[upstream id org/model-a]" in row.methodology
    assert "Hindi average WER" in row.methodology
    assert session.query(ModelReleaseSignal).count() == 0
    assert session.query(PaperTask).filter(PaperTask.paper_id == 1).count() == 1


def test_new_language_row_takes_open_weights_from_the_english_row():
    session = _language_session()
    table = _table()
    table["data"][1][1] = _cell("https://vendor.ai/model-a", "org/model-a")
    entries = lang.parse_language_table(table, label=HINDI)
    assert not entries[1].is_open

    stats = _sync_language(session, HINDI_SLUG, entries)

    assert (stats.created, stats.auto_matched) == (1, ["model-a"])
    row = session.query(Evaluation).filter(Evaluation.dataset_id == HINDI_ID).one()
    assert (row.paper_id, row.is_open) == (1, True)
    assert row.hf_model_url == "https://huggingface.co/Org/Model-A"
    assert row.num_parameters == 600_000_000


def test_language_board_reuses_engine_english_rows():
    session = _session(None, LANGUAGE_BOARDS_BY_SLUG[HINDI_SLUG])
    session.add(
        _legacy(
            1,
            "org/model-a",
            model_name="model-a",
            is_open=True,
            hf_model_url="https://huggingface.co/org/model-a",
        )
    )
    session.commit()
    _sync(session, [OpenAsrEntry("org/model-a (gpu)", 1, 5.0, None, True)])
    english = session.query(Evaluation).one()
    assert "[upstream id org/model-a]" in english.methodology

    stats = _sync_language(
        session, HINDI_SLUG, [OpenAsrEntry("Org/Model-A", 1, 9.0, None, True)]
    )

    assert (stats.created, stats.auto_matched) == (1, ["Model-A"])
    row = _language_rows(session, HINDI_ID)["Model-A"]
    assert (row.paper_id, row.is_open) == (1, True)
    assert session.query(ModelReleaseSignal).count() == 0


def test_language_falls_back_to_the_catalog_without_radar_signals():
    session = _language_session()
    session.add(
        Paper(
            id=4,
            title="Introducing Api-1",
            source="external",
            source_url="https://vendor.ai/api-1-technical-report.pdf",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 4)
    session.commit()
    entries = lang.parse_language_table(_table(), label=HINDI)

    stats = _sync_language(session, HINDI_SLUG, entries)

    assert sorted(stats.auto_matched) == ["api-1", "model-a"]
    assert stats.unreviewed == []
    rows = _language_rows(session, HINDI_ID)
    assert rows["api-1"].paper_id == 4
    assert session.query(ModelReleaseSignal).count() == 0


def test_languages_are_independent():
    session = _language_session()
    hindi = lang.parse_language_table(_table(), label=HINDI)
    german = [OpenAsrEntry("org/model-a", 1, 7.2, 90.0, True)]

    _sync_language(session, HINDI_SLUG, hindi)
    german_stats = _sync_language(session, GERMAN_SLUG, german)
    hindi_again = _sync_language(session, HINDI_SLUG, hindi)

    assert german_stats.created == 1
    assert (hindi_again.created, hindi_again.changed, hindi_again.deleted) == (
        0,
        0,
        [],
    )
    assert _language_rows(session, HINDI_ID)["model-a"].metrics == {
        "WER": 9.6,
        "RTFx": 120.0,
    }
    german_row = _language_rows(session, GERMAN_ID)["model-a"]
    assert german_row.metrics == {"WER": 7.2, "RTFx": 90.0}
    assert "German average WER" in german_row.methodology
    assert (
        session.query(Evaluation).filter(Evaluation.dataset_id == DATASET_ID).count()
        == 2
    )


def test_reviewed_models_take_the_english_rows_metadata():
    """A reviewed model's English row, not the reviewed map alone, supplies a
    new language row's parameter count and open-weight flag."""
    session = _session({}, LANGUAGE_BOARDS_BY_SLUG[HINDI_SLUG])
    session.add(
        _legacy(
            1,
            DISTIL,
            model_name="distil-large-v3.5",
            is_open=True,
            hf_model_url=f"https://huggingface.co/{DISTIL}",
            num_parameters=756_000_000,
        )
    )
    session.commit()

    _sync_language(session, HINDI_SLUG, [OpenAsrEntry(DISTIL, 1, 12.0, None, False)])

    row = session.query(Evaluation).filter(Evaluation.dataset_id == HINDI_ID).one()
    assert (row.paper_id, row.is_open, row.num_parameters) == (1, True, 756_000_000)
    assert row.hf_model_url == f"https://huggingface.co/{DISTIL}"


def test_a_reviewed_model_missing_from_english_binds_its_arxiv_paper():
    session = _session({}, LANGUAGE_BOARDS_BY_SLUG[HINDI_SLUG])

    stats = _sync_language(
        session, HINDI_SLUG, [OpenAsrEntry(DISTIL.upper(), 1, 12.0, None, True)]
    )

    assert len(stats.auto_matched) == 1
    row = session.query(Evaluation).filter(Evaluation.dataset_id == HINDI_ID).one()
    assert row.paper_id == 1
