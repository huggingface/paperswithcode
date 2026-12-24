"""Parser, fetch and engine tests for the living CoArena board."""

from dataclasses import replace
from datetime import date

import httpx
import pytest

from backend.models.database import Evaluation, ModelReleaseSignal, Paper, PaperTask
from backend.services.leaderboard_sync.coarena import (
    BOARD,
    COARENA_ENDPOINT,
    METRIC_NAME,
    MODEL_PAPER_IDENTITIES,
    CoArenaEntry,
    fetch_coarena,
    leaderboard_entries,
    parse_coarena_leaderboard,
)
from backend.services.leaderboard_sync.engine import LiveLeaderboardSyncService
from backend.tests.evaluation.live_board_db import (
    board_session,
    legacy_row,
    rows_by_name,
)
from backend.tests.evaluation.model_evidence import add_release_evidence

LEGACY_PREFIX = "Managed by the Papers with Code CoArena live sync."
TEST_BOARD = replace(BOARD, min_selected=1)
FABLE_5 = MODEL_PAPER_IDENTITIES["fable-5"].source_url


def _session():
    return board_session(BOARD, {1: FABLE_5, 2: "2607.24653"})


def _legacy(paper_id: int, name: str, upstream_id: str) -> Evaluation:
    return legacy_row(
        BOARD,
        paper_id,
        name,
        methodology=(
            f"{LEGACY_PREFIX} upstream_id={upstream_id}; basis=bradley_terry; "
            "status=ranked; 95% CI ±20; win rate 0.400; online Elo 990.000; "
            "fetched 2026-11-01T00:00:00+00:00."
        ),
        metrics={METRIC_NAME: 900.0},
        evaluated_on=date(2026, 11, 1),
    )


def _payload_row(index: int) -> dict:
    return {
        "id": f"model-{index}",
        "name": f"Model {index}",
        "effort": "medium",
        "onlineElo": 1000 + index,
        "elo": 1005 + index,
        "ratingBasis": "bradley_terry",
        "rated": True,
        "hasRuns": True,
        "ratingStatus": "ranked",
        "winRate": 0.4,
        "ci": 30,
        "company": "Example",
    }


def _entry(model_id: str, name: str, elo: float) -> CoArenaEntry:
    return CoArenaEntry(
        id=model_id,
        name=name,
        effort="medium",
        elo=elo,
        online_elo=elo + 1,
        rating_basis="bradley_terry",
        rating_status="ranked",
        win_rate=0.5,
        ci=25,
        company="Example",
    )


def test_parser_accepts_stable_rating_status():
    rows = [_payload_row(index) for index in range(5)]
    rows[0]["ratingStatus"] = "stable"

    entries = parse_coarena_leaderboard({"entries": rows})

    assert entries[0].rating_status == "stable"
    assert entries[1].rating_status == "ranked"


def test_parser_rejects_truncated_duplicate_or_unrated_data():
    with pytest.raises(ValueError, match="expected 5-100"):
        parse_coarena_leaderboard({"entries": []})

    rows = [_payload_row(index) for index in range(5)]
    rows[-1]["id"] = rows[0]["id"]
    with pytest.raises(ValueError, match="duplicate"):
        parse_coarena_leaderboard({"entries": rows})

    rows = [_payload_row(index) for index in range(5)]
    rows[-1]["rated"] = False
    with pytest.raises(ValueError, match="unrated"):
        parse_coarena_leaderboard({"entries": rows})

    rows = [_payload_row(index) for index in range(5)]
    rows[-1]["hasRuns"] = False
    with pytest.raises(ValueError, match="unrated"):
        parse_coarena_leaderboard({"entries": rows})

    rows = [_payload_row(index) for index in range(5)]
    rows[-1]["ratingStatus"] = "pending"
    with pytest.raises(ValueError, match="rating status is invalid"):
        parse_coarena_leaderboard({"entries": rows})


def test_parser_skips_placeholders_without_runs():
    rows = [_payload_row(index) for index in range(5)]
    rows.append(
        {
            "id": "model-0",
            "name": "Model 0",
            "elo": 1000,
            "rated": False,
            "hasRuns": False,
            "ratingStatus": None,
        }
    )

    entries = parse_coarena_leaderboard({"entries": rows})

    assert [entry.id for entry in entries] == [f"model-{i}" for i in range(5)]


def test_fetch_coarena_returns_entries_keyed_by_upstream_id():
    payload = {"entries": [_payload_row(index) for index in range(5)]}

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == COARENA_ENDPOINT
        return httpx.Response(200, json=payload)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        entries = fetch_coarena(client)

    first = entries[0]
    assert (first.name, first.key, first.value, first.lab) == (
        "Model 0",
        "model-0",
        1005,
        "Example",
    )
    assert first.detail == (
        "Elo 1005.0 (95% CI ±30; win rate 0.400; ranked, bradley-terry rating)"
    )


def test_engine_adopts_legacy_rows_by_upstream_id_and_retires_dropped_ids():
    session = _session()
    fable = _legacy(1, "Old Fable label", "fable-5")
    gone = _legacy(1, "Gone", "gone-model")
    manual = legacy_row(
        BOARD, 1, "Manual row", methodology="Human curated", metrics={METRIC_NAME: 1}
    )
    session.add_all([fable, gone, manual])
    session.commit()
    fable_id = fable.id
    entries = leaderboard_entries(
        [
            _entry("fable-5", "Claude Fable 5", 1043.877),
            _entry("kimi-k3", "Kimi K3", 1006.5),
            _entry("ghost-1", "Ghost 1", 1000),
        ]
    )

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)

    assert (stats.matched, stats.created, stats.renamed) == (2, 1, 1)
    assert stats.deleted == ["Gone"]
    assert stats.unreviewed == ["Ghost 1"]
    rows = rows_by_name(session)
    assert set(rows) == {"Claude Fable 5", "Kimi K3", "Manual row"}
    fable = rows["Claude Fable 5"]
    assert (fable.id, fable.metrics) == (fable_id, {METRIC_NAME: 1043.877})
    assert fable.evaluated_on == date(2026, 11, 1)
    assert fable.methodology.startswith(
        f'{LEGACY_PREFIX} Official leaderboard entry "Claude Fable 5" '
        "[upstream id fable-5]: Elo 1043.9"
    )
    assert rows["Kimi K3"].is_open is True
    assert {pt.paper_id for pt in session.query(PaperTask)} == {1, 2}

    second = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)
    assert (second.created, second.changed, second.deleted) == (0, 0, [])
    assert session.query(Evaluation).count() == 3


def test_current_model_with_missing_paper_keeps_its_legacy_row():
    session = _session()
    session.add(_legacy(1, "Claude Opus 5", "opus-5"))
    session.commit()

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(
        leaderboard_entries(
            [_entry("fable-5", "Claude Fable 5", 1040), _entry("opus-5", "Opus", 1)]
        )
    )

    assert stats.missing_papers == ["Opus"]
    assert stats.deleted == []
    assert rows_by_name(session)["Claude Opus 5"].metrics == {METRIC_NAME: 900.0}


def test_null_company_does_not_block_other_rated_models():
    rows = [_payload_row(index) for index in range(5)]
    rows[0]["company"] = None
    entries = parse_coarena_leaderboard({"entries": rows})
    assert len(entries) == 5
    assert entries[0].company is None
    assert entries[0].id == "model-0"


@pytest.mark.parametrize("company", ["", " ", 42, {}, "x" * 256])
def test_company_still_rejects_malformed_non_null_values(company):
    rows = [_payload_row(index) for index in range(5)]
    rows[0]["company"] = company
    with pytest.raises(ValueError, match="invalid company"):
        parse_coarena_leaderboard({"entries": rows})


@pytest.mark.parametrize(
    ("model_id", "source_url"),
    [
        ("gpt-6-1-terra", "https://openai.com/index/introducing-gpt-6-1-terra"),
        ("kimi-k3-1-pro", "https://www.kimi.com/blog/kimi-k3-1-pro"),
    ],
)
def test_reviewed_models_resolve_to_release_pages(model_id, source_url):
    assert MODEL_PAPER_IDENTITIES[model_id].source_url == source_url


def test_unknown_models_match_announcements_or_become_radar_signals():
    session = _session()
    session.add(
        Paper(
            id=3,
            title="Introducing Nova Agent 2",
            source="external",
            source_url="https://example.com/nova-agent-2",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 3)
    session.commit()
    entries = leaderboard_entries(
        [
            _entry("fable-5", "Claude Fable 5", 1040),
            _entry("nova-agent-2", "Nova Agent 2", 1100),
            replace(_entry("ghost-1", "Ghost 1", 1000), company="Ghost Labs"),
        ]
    )

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)

    assert stats.auto_matched == ["Nova Agent 2"]
    assert stats.unreviewed == ["Ghost 1"]
    row = session.query(Evaluation).filter(Evaluation.paper_id == 3).one()
    assert (row.model_name, row.metrics) == ("Nova Agent 2", {METRIC_NAME: 1100})
    signal = session.query(ModelReleaseSignal).one()
    assert (signal.lab, signal.model_name) == ("Ghost Labs", "Ghost 1")

    second = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)
    assert (second.created, second.changed) == (0, 0)
    assert session.query(Evaluation).filter(Evaluation.paper_id == 3).count() == 1


def test_parse_accepts_rows_without_provider_model_field():
    payload = {"entries": [_payload_row(index) for index in range(6)]}
    for row in payload["entries"]:
        row.pop("model", None)
    entries = parse_coarena_leaderboard(payload)
    assert [entry.id for entry in entries] == [f"model-{i}" for i in range(6)]


def test_renamed_entry_keeps_its_row_by_upstream_id():
    session = _session()
    session.add(
        Paper(
            id=3,
            title="Introducing Nova Agent 2",
            source="external",
            source_url="https://example.com/nova-agent-2",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 3)
    session.commit()
    fable = _entry("fable-5", "Claude Fable 5", 1040)
    LiveLeaderboardSyncService(session, TEST_BOARD).sync(
        leaderboard_entries([fable, _entry("nova-agent-2", "Nova Agent 2", 1100)])
    )
    row = session.query(Evaluation).filter(Evaluation.paper_id == 3).one()
    assert '"Nova Agent 2" [upstream id nova-agent-2]: ' in row.methodology
    row.methodology += " Reviewer note."
    row.evaluated_on = date(2026, 11, 1)
    session.commit()
    row_id = row.id

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(
        leaderboard_entries([fable, _entry("nova-agent-2", "Nova Agent Two", 1110)])
    )

    assert stats.deleted == []
    assert stats.missing_upstream == []
    row = session.query(Evaluation).filter(Evaluation.paper_id == 3).one()
    assert (row.id, row.evaluated_on) == (row_id, date(2026, 11, 1))
    assert row.methodology.endswith("Reviewer note.")
