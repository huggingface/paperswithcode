"""Parser and engine tests for the Artificial Analysis TTS quality board."""

import json
from dataclasses import replace

import pytest

from backend.models.database import Evaluation, PaperTask
from backend.services.leaderboard_sync import artificial_analysis_tts as tts
from backend.services.leaderboard_sync.artificial_analysis import PaperIdentity
from backend.services.leaderboard_sync.boards import BOARD_SYNCS
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.ownership import managed_methodology_prefix
from backend.services.leaderboard_sync.engine import LiveLeaderboardSyncService
from backend.tests.evaluation.live_board_db import (
    board_session,
    legacy_row,
    rows_by_name,
)

PREFIX = managed_methodology_prefix("Artificial Analysis TTS")
LEGACY_METHODOLOGY = (
    f"{PREFIX} Provider Voice Arena Quality Elo; fetched "
    "2026-08-28T12:30:00+00:00. Score is stored exactly as published by "
    "Artificial Analysis."
)


def _model(
    slug: str,
    *,
    name: str | None = None,
    quality_elo: float | None = 1_100.5,
    is_open: bool | None = False,
) -> dict:
    return {
        "id": f"id-{slug}",
        "name": name or slug.replace("-", " ").title(),
        "shortName": name or slug.replace("-", " ").title(),
        "slug": slug,
        "url": f"/text-to-speech/models/{slug}",
        "providersUrl": f"/text-to-speech/providers/{slug}",
        "qualityElo": quality_elo,
        "highlight": False,
        "releaseDate": "2026-08-01",
        "isOpenWeights": is_open,
        "creator": {"name": "Example Lab"},
    }


def _next_html(models: list[dict]) -> str:
    payload = json.dumps(
        [1, "0:" + json.dumps({"providers": [{"model": model} for model in models]})]
    )
    return f"<html><body><script>self.__next_f.push({payload})</script></body></html>"


def test_parse_extracts_reviewed_models_from_next_payload(monkeypatch):
    monkeypatch.setattr(
        tts,
        "MODEL_PAPER_IDENTITIES",
        {
            "model-a": PaperIdentity(arxiv_id="2608.00001", is_open=True),
            "model-b": PaperIdentity(arxiv_id="2608.00002"),
        },
    )
    monkeypatch.setattr(tts, "MIN_EXPECTED_MODELS", 2)
    html = _next_html(
        [
            _model("model-a", name="Model A", quality_elo=1_234.5, is_open=True),
            _model("model-a", name="Model A", quality_elo=1_234.5, is_open=True),
            _model("model-b", name="Model B", quality_elo=987.25),
            _model("unreviewed", quality_elo=999.0),
        ]
    )

    entries = tts.parse_artificial_analysis_tts_leaderboard(html)

    assert entries == [
        tts.ArtificialAnalysisTtsEntry("model-a", "Model A", 1_234.5, True),
        tts.ArtificialAnalysisTtsEntry("model-b", "Model B", 987.25, False),
    ]


def test_parse_uses_reviewed_open_status_when_upstream_flag_is_missing(monkeypatch):
    monkeypatch.setattr(
        tts,
        "MODEL_PAPER_IDENTITIES",
        {"model-a": PaperIdentity(arxiv_id="2608.00001", is_open=True)},
    )
    monkeypatch.setattr(tts, "MIN_EXPECTED_MODELS", 1)
    model = _model("model-a")
    model.pop("isOpenWeights")

    entries = tts.parse_artificial_analysis_tts_leaderboard(_next_html([model]))

    assert entries == [
        tts.ArtificialAnalysisTtsEntry("model-a", "Model A", 1_100.5, True)
    ]


def test_parse_rejects_missing_reviewed_model(monkeypatch):
    monkeypatch.setattr(
        tts,
        "MODEL_PAPER_IDENTITIES",
        {
            "model-a": PaperIdentity(arxiv_id="2608.00001"),
            "model-b": PaperIdentity(arxiv_id="2608.00002"),
        },
    )
    monkeypatch.setattr(tts, "MIN_EXPECTED_MODELS", 1)

    with pytest.raises(ValueError, match="missing reviewed models.*model-b"):
        tts.parse_artificial_analysis_tts_leaderboard(_next_html([_model("model-a")]))


def _current_reviewed_catalog() -> list[dict]:
    slugs = (set(tts.MODEL_PAPER_IDENTITIES) - {"st260629"}) | {"step-audio-2.5-tts"}
    return [
        *[_model(slug) for slug in sorted(slugs)],
        *[_model(f"unreviewed-{index}") for index in range(tts.MIN_EXPECTED_MODELS)],
    ]


def test_parse_requires_current_stepaudio_catalog_model():
    entries = tts.parse_artificial_analysis_tts_leaderboard(
        _next_html(_current_reviewed_catalog())
    )

    assert len(entries) == 13
    assert "st260629" not in {entry.slug for entry in entries}
    assert "step-audio-2.5-tts" in {entry.slug for entry in entries}
    assert tts.MODEL_PAPER_IDENTITIES["step-audio-2.5-tts"].arxiv_id == "2605.23463"


def test_parse_accepts_catalog_without_retired_vibevoice_7b():
    catalog = _current_reviewed_catalog()
    assert "vibe-voice-7b" not in {model["slug"] for model in catalog}

    entries = tts.parse_artificial_analysis_tts_leaderboard(_next_html(catalog))

    assert "vibe-voice-1-5b" in {entry.slug for entry in entries}


def test_retired_stepaudio_slug_cannot_replace_current_required_model():
    models = [
        model
        for model in _current_reviewed_catalog()
        if model["slug"] != "step-audio-2.5-tts"
    ]
    models.append(_model("st260629"))

    with pytest.raises(ValueError, match="missing reviewed models.*step-audio-2.5-tts"):
        tts.parse_artificial_analysis_tts_leaderboard(_next_html(models))


def _board(*slugs: str):
    return replace(
        tts.BOARD,
        identities={
            slug: ModelIdentity(slug, arxiv_id="2608.00001", is_open=True)
            for slug in slugs
        },
        min_selected=1,
    )


def _session():
    return board_session(tts.BOARD, {9: "2608.00001"})


def _sync(session, board, *entries, commit=True):
    return LiveLeaderboardSyncService(session, board).sync(
        tts.leaderboard_entries(
            [tts.ArtificialAnalysisTtsEntry(*entry) for entry in entries]
        ),
        commit=commit,
    )


def _legacy(slug: str, model_name: str, methodology: str | None):
    return legacy_row(
        tts.BOARD,
        9,
        model_name,
        metrics={tts.METRIC_NAME: 1.0},
        source_url=f"{tts.SOURCE_URL_PREFIX}{slug}",
        methodology=methodology,
    )


def test_legacy_rows_are_revised_in_place_and_hand_rows_kept():
    session = _session()
    managed = _legacy("model-a", "Old label", LEGACY_METHODOLOGY)
    manual = _legacy("model-a", "Manual result", None)
    session.add_all([managed, manual])
    session.commit()
    managed_id = managed.id
    manual_values = (manual.paper_id, manual.metrics, manual.source_url, None)
    board = _board("model-a")
    entry = ("model-a", "Model A", 1_234.5, True)

    first = _sync(session, board, entry)
    second = _sync(session, board, entry)

    assert (first.created, first.renamed, first.changed) == (0, 1, 1)
    assert (second.created, second.renamed, second.changed) == (0, 0, 0)
    rows = rows_by_name(session)
    assert set(rows) == {"Model A", "Manual result"}
    row = rows["Model A"]
    assert (row.id, row.paper_id, row.metrics) == (
        managed_id,
        9,
        {tts.METRIC_NAME: 1_234.5},
    )
    assert "[upstream id model-a]" in row.methodology
    assert "Provider Voice Arena Quality Elo 1234.5" in row.methodology
    kept = rows["Manual result"]
    assert (kept.paper_id, kept.metrics, kept.source_url, kept.methodology) == (
        manual_values
    )
    assert session.query(PaperTask).one().source == "auto"


def test_one_task_tag_when_model_variants_share_a_paper():
    session = _session()

    stats = _sync(
        session,
        _board("model-a", "model-a-flash"),
        ("model-a", "Model A", 1_234.5, True),
        ("model-a-flash", "Model A Flash", 1_200.0, True),
    )

    assert (stats.created, stats.matched) == (2, 2)
    assert all(row.is_open for row in session.query(Evaluation))
    assert session.query(PaperTask).count() == 1


@pytest.mark.parametrize("commit", [False, True])
def test_managed_rows_of_retired_slugs_are_deleted(commit):
    session = _session()
    session.add_all(
        [
            _legacy("st260629", "Retired managed", LEGACY_METHODOLOGY),
            _legacy("st260629", "Manual result", "Manually entered"),
        ]
    )
    session.commit()

    stats = _sync(
        session,
        _board("step-audio-2.5-tts"),
        ("step-audio-2.5-tts", "StepAudio 2.5 TTS", 1178.89, False),
        commit=commit,
    )

    names = set(rows_by_name(session))
    assert "Manual result" in names
    assert ("Retired managed" in names) is not commit
    assert ("StepAudio 2.5 TTS" in names) is commit
    assert stats.deleted == ["Retired managed"]


def test_reviewed_model_without_published_elo_is_skipped():
    catalog = _current_reviewed_catalog()
    for model in catalog:
        if model["slug"] == "step-audio-2.5-tts":
            model["qualityElo"] = None

    entries = tts.parse_artificial_analysis_tts_leaderboard(_next_html(catalog))

    assert len(entries) == 12
    assert "step-audio-2.5-tts" not in {entry.slug for entry in entries}
    assert len(entries) >= tts.BOARD.min_selected


def test_reviewed_model_with_non_numeric_elo_still_aborts():
    catalog = _current_reviewed_catalog()
    for model in catalog:
        if model["slug"] == "step-audio-2.5-tts":
            model["qualityElo"] = "1178"

    with pytest.raises(TypeError, match="Quality Elo is invalid"):
        tts.parse_artificial_analysis_tts_leaderboard(_next_html(catalog))


def test_board_is_registered_with_a_reviewed_model_floor():
    sync = BOARD_SYNCS["sync_artificial_analysis"]
    assert tts.BOARD in sync.boards
    assert tts.BOARD.min_selected == tts.MIN_SCORED_REVIEWED_MODELS
    assert tts.BOARD.min_selected < len(tts.MODEL_PAPER_IDENTITIES)
    assert set(tts.BOARD.identities) == set(tts.MODEL_PAPER_IDENTITIES)
