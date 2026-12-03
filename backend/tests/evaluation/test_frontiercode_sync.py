"""Page parsing and engine tests for the living FrontierCode 2.0 board."""

import json
from dataclasses import replace

import httpx
import pytest

from backend.models.database import Evaluation, ModelReleaseSignal, Paper, PaperTask
from backend.services.leaderboard_sync import frontiercode as fc
from backend.services.leaderboard_sync.boards import BOARD_SYNCS
from backend.services.leaderboard_sync.frontiercode import (
    BOARD,
    FRONTIERCODE_SOURCE_URL,
    PASS_RATE,
    SCORE,
    fetch_frontiercode,
    fetch_frontiercode_leaderboard,
    leaderboard_entries,
    leaderboard_payload,
    parse_frontiercode_leaderboard,
    select_best_entries,
)
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.engine import LiveLeaderboardSyncService
from backend.tests.evaluation.live_board_db import (
    board_session,
    legacy_row,
    rows_by_name,
)
from backend.tests.evaluation.model_evidence import add_release_evidence

IDENTITIES = {
    f"Model {index}": ModelIdentity(
        f"Model {index}", arxiv_id=f"2608.{index:05d}", is_open=index % 2 == 0
    )
    for index in range(20)
}
TEST_BOARD = replace(BOARD, identities=IDENTITIES)


def _payload() -> dict:
    models = [f"Model {index}" for index in range(20)]
    return {
        "models": models,
        "colors": {},
        "lab_colors": {},
        "harness": {model: "Devin CLI" for model in models},
        "efforts": {model: ["low", "high"] for model in models},
        "subsets": {"main": 132},
        "data": {
            model: {
                "low": {"main": {"new_score": 0.30, "correct": 0.35}},
                "high": {"main": {"new_score": 0.50, "correct": 0.55}},
            }
            for model in models
        },
    }


def _page(payload: dict) -> str:
    flight = (
        '37:["$","section",null,{"id":"leaderboard","children":["$","$L56",null,'
        f'{{"payload":{json.dumps(payload, separators=(",", ":"))}}}]}}]\n'
    )
    return (
        "<html><body><script>"
        f"self.__next_f.push([1,{json.dumps(flight)}])"
        "</script></body></html>"
    )


def _session():
    return board_session(
        TEST_BOARD, {1000 + index: f"2608.{index:05d}" for index in range(20)}
    )


def _sync(session, payload: dict | None = None, *, board=TEST_BOARD, commit=True):
    entries = leaderboard_entries(parse_frontiercode_leaderboard(payload or _payload()))
    return LiveLeaderboardSyncService(session, board).sync(entries, commit=commit)


def test_fetch_reads_the_payload_streamed_in_the_page():
    page = _page(_payload())

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == FRONTIERCODE_SOURCE_URL
        return httpx.Response(200, text=page)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        leaderboard = fetch_frontiercode_leaderboard(client)
        entries = fetch_frontiercode(client)

    assert len(leaderboard.entries) == 40
    assert len(select_best_entries(leaderboard.entries)) == 20
    first = {entry.name: entry for entry in entries}["Model 0"]
    assert (first.value, first.extra_metrics, first.harness) == (
        50.0,
        {PASS_RATE: 55.0},
        "Devin CLI",
    )
    assert "best reasoning effort (high)" in first.detail


def test_page_must_carry_exactly_one_leaderboard_payload():
    with pytest.raises(ValueError, match="0 leaderboard payloads"):
        leaderboard_payload('<html><script>self.__next_f.push([1,"x"])</script>')
    page = _page(_payload())
    with pytest.raises(ValueError, match="2 leaderboard payloads"):
        leaderboard_payload(page + page)


def test_parser_rejects_truncated_or_changed_upstream_data():
    payload = _payload()
    payload["models"] = payload["models"][:10]
    with pytest.raises(ValueError, match="returned 10 models"):
        parse_frontiercode_leaderboard(payload)

    payload = _payload()
    payload["subsets"] = {"main": 100, "extended": 150}
    with pytest.raises(ValueError, match="subset sizes changed"):
        parse_frontiercode_leaderboard(payload)

    payload = _payload()
    payload["data"]["Model 0"]["high"]["main"]["new_score"] = 1.1
    with pytest.raises(ValueError, match="outside 0-1"):
        parse_frontiercode_leaderboard(payload)


def test_board_publishes_both_metrics_and_is_idempotent():
    session = _session()

    first = _sync(session)

    assert (first.matched, first.created) == (20, 20)
    row = rows_by_name(session)["Model 0"]
    assert (row.paper_id, row.is_open, row.harness, row.source_url) == (
        1000,
        True,
        "Devin CLI",
        FRONTIERCODE_SOURCE_URL,
    )
    assert row.metrics == {SCORE: 50.0, PASS_RATE: 55.0}
    assert row.methodology.endswith(BOARD.protocol)
    assert session.query(PaperTask).count() == 20

    again = _sync(session)
    assert (again.created, again.changed) == (0, 0)


def test_launch_post_rows_are_adopted_and_other_hand_rows_kept():
    session = _session()
    launch = legacy_row(
        BOARD,
        1000,
        "Model 0",
        methodology="Best reasoning effort per model, as reported by Cognition.",
        metrics={SCORE: 45.5},
        source_url="https://cognition.com/blog/frontier-code-2.0",
    )
    other = legacy_row(
        BOARD,
        1001,
        "Unlisted Model",
        methodology="Model card table.",
        metrics={SCORE: 31.0},
    )
    session.add_all([launch, other])
    session.commit()
    launch_id = launch.id

    stats = _sync(session)

    assert (stats.adopted, stats.created, stats.deleted) == (1, 19, [])
    rows = rows_by_name(session)
    adopted = rows["Model 0"]
    assert (adopted.id, adopted.harness, adopted.metrics) == (
        launch_id,
        "Devin CLI",
        {SCORE: 50.0, PASS_RATE: 55.0},
    )
    assert adopted.source_url == FRONTIERCODE_SOURCE_URL
    assert adopted.methodology.endswith(
        "Best reasoning effort per model, as reported by Cognition."
    )
    assert rows["Unlisted Model"].methodology == "Model card table."


def test_dry_run_rolls_back():
    session = _session()

    stats = _sync(session, commit=False)

    assert stats.created == 20
    assert session.query(Evaluation).count() == 0


def test_unreviewed_models_are_auto_matched_or_handed_to_the_radar():
    identities = {
        name: identity
        for name, identity in IDENTITIES.items()
        if name not in ("Model 18", "Model 19")
    }
    session = _session()
    session.get(Paper, 1018).title = "Model 18"
    session.get(Paper, 1019).title = "Benchmarking Model 19 on Long Tasks"
    add_release_evidence(session, 1018)
    session.commit()
    payload = _payload()
    payload["colors"] = {"Model 18": "#111", "Model 19": "#222"}
    payload["lab_colors"] = {"Lab A": "#111", "Lab B": "#222"}

    stats = _sync(session, payload, board=replace(TEST_BOARD, identities=identities))

    assert (stats.auto_matched, stats.unreviewed) == (
        ["Model 18 (Devin CLI)"],
        ["Model 19 (Devin CLI)"],
    )
    row = rows_by_name(session)["Model 18"]
    assert (row.paper_id, row.is_open) == (1018, False)
    signal = session.query(ModelReleaseSignal).one()
    assert (signal.lab, signal.model_name) == ("Lab B", "Model 19")
    assert signal.lead_url == FRONTIERCODE_SOURCE_URL


def test_lab_is_unknown_when_its_color_is_shared():
    payload = _payload()
    payload["colors"] = {"Model 0": "#111", "Model 1": "#222"}
    payload["lab_colors"] = {"Lab A": "#111", "Lab B": "#111", "Lab C": "#222"}
    labs = {
        entry.model: entry.lab
        for entry in parse_frontiercode_leaderboard(payload).entries
    }
    assert (labs["Model 0"], labs["Model 1"], labs["Model 2"]) == ("", "Lab C", "")


def test_board_targets_frontiercode_2_and_names_catalog_models():
    assert BOARD_SYNCS["sync_frontiercode"].board is BOARD
    assert BOARD.dataset_slug == "frontiercode-2-0"
    assert len(fc.MODEL_PAPER_IDENTITIES) >= BOARD.min_selected
    catalog_names = {
        "GLM 5.2": "GLM-5.2",
        "GLM 5.3": "GLM-5.3",
        "GLM 5.3 Flash": "GLM-5.3-Flash",
        "DeepSeek V4 Flash 0731": "DeepSeek-V4-Flash-0731",
        "DeepSeek V4.1 Flash": "DeepSeek-V4.1-Flash",
        "DeepSeek V4.1 Flash 1017": "DeepSeek-V4.1-Flash-1017",
    }
    assert {
        name: fc.MODEL_PAPER_IDENTITIES[name].model_name for name in catalog_names
    } == catalog_names
