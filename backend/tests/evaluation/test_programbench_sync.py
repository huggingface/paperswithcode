"""Parser, fetch and engine tests for the living ProgramBench board."""

import json
from dataclasses import replace
from datetime import date

import httpx
import pytest

from backend.models.database import Evaluation, PaperTask
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.ownership import managed_methodology_prefix
from backend.services.leaderboard_sync.engine import LiveLeaderboardSyncService
from backend.services.leaderboard_sync.programbench import (
    ALMOST_RESOLVED_METRIC_NAME,
    AVERAGE_PASS_RATE_METRIC_NAME,
    BOARD,
    HARNESS_NAME,
    MODEL_PAPER_IDENTITIES,
    PRIMARY_METRIC_NAME,
    PROGRAMBENCH_URL,
    ProgramBenchEntry,
    fetch_programbench,
    leaderboard_entries,
    parse_programbench_leaderboard,
)
from backend.tests.evaluation.live_board_db import (
    board_session,
    legacy_row,
    rows_by_name,
)

LEGACY_PREFIX = managed_methodology_prefix("ProgramBench")
PAPER_A = "https://example.com/a"
PAPER_B = "https://example.com/b"
TEST_BOARD = replace(
    BOARD,
    identities={
        "model-a-xhigh": ModelIdentity("model-a-xhigh", source_url=PAPER_A),
        "model-b": ModelIdentity("model-b", source_url=PAPER_B, is_open=True),
    },
    min_selected=1,
)


def _html(count: int = 15) -> str:
    results = [
        {
            "model": f"Model {index}",
            "provider": "Example AI",
            "slug": f"model-{index}",
            "score": 0.5 + index / 100,
            "near": index / 100,
            "date": 1785628800000,
        }
        for index in range(count)
    ]
    rows = "".join(
        f"""
        <tr data-href="/run/model-{index}/" data-provider="Example AI">
          <td><span class="model-name">Model {index}</span></td>
          <td class="col-agent">{HARNESS_NAME}</td>
          <td class="col-num resolved-highlight">{index / 10}%</td>
          <td class="col-num col-cost">$1.00</td>
        </tr>
        """
        for index in range(count)
    )
    return f"""
        <html><body>
          <table class="lb-table"><tbody>{rows}</tbody></table>
          <script>var results = {json.dumps(results)};</script>
        </body></html>
        """


def _entry(
    upstream_id: str,
    model: str,
    resolved: float = 1,
    *,
    almost_resolved: float = 10,
    average_test_pass_rate: float = 70,
) -> ProgramBenchEntry:
    return ProgramBenchEntry(
        upstream_id=upstream_id,
        model=model,
        provider="Example AI",
        harness=HARNESS_NAME,
        average_test_pass_rate=average_test_pass_rate,
        resolved=resolved,
        almost_resolved=almost_resolved,
        evaluated_on=date(2026, 8, 2),
        source_url=f"{PROGRAMBENCH_URL}run/{upstream_id}/",
    )


def _legacy(paper_id: int, name: str, upstream_id: str, **metrics) -> Evaluation:
    return legacy_row(
        BOARD,
        paper_id,
        name,
        harness=HARNESS_NAME,
        methodology=(
            f"{LEGACY_PREFIX} upstream_id={upstream_id}; average hidden "
            "behavioral-test pass rate across the published task set; "
            "resolved=1%; almost_resolved=10%."
        ),
        metrics=metrics
        or {
            PRIMARY_METRIC_NAME: 1.0,
            ALMOST_RESOLVED_METRIC_NAME: 10.0,
            AVERAGE_PASS_RATE_METRIC_NAME: 60.0,
        },
        evaluated_on=date(2026, 7, 1),
        source_url=f"{PROGRAMBENCH_URL}run/{upstream_id}/",
    )


def test_fetch_reads_every_metric_from_the_server_rendered_board():
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == PROGRAMBENCH_URL
        return httpx.Response(200, text=_html())

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        entries = fetch_programbench(client)

    assert len(entries) == 15
    last = entries[-1]
    assert (last.name, last.value, last.harness, last.lab) == (
        "Model 14",
        1.4,
        HARNESS_NAME,
        "Example AI",
    )
    assert last.extra_metrics == {
        ALMOST_RESOLVED_METRIC_NAME: 14,
        AVERAGE_PASS_RATE_METRIC_NAME: 64,
    }
    assert (last.key, last.source_url, last.evaluated_on) == (
        "model-14",
        f"{PROGRAMBENCH_URL}run/model-14/",
        date(2026, 8, 2),
    )


def test_parser_rejects_truncated_boards_but_not_new_runs():
    with pytest.raises(ValueError, match="expected 15-60"):
        parse_programbench_leaderboard(_html(14))
    assert len(parse_programbench_leaderboard(_html())) == 15


def test_parser_requires_the_payload_almost_resolved_rate():
    html = _html().replace('"near": 0.03, ', "")
    with pytest.raises(TypeError, match="near is invalid for model-3"):
        parse_programbench_leaderboard(html)


def test_effort_suffix_is_dropped_only_for_catalog_matching():
    (entry,) = leaderboard_entries([_entry("gpt-6-astra-max", "GPT 6 Astra (max)")])
    assert (entry.name, entry.model.name) == ("GPT 6 Astra (max)", "GPT 6 Astra")


def test_every_reviewed_run_resolves_a_paper_identity():
    assert len(MODEL_PAPER_IDENTITIES) >= BOARD.min_selected
    assert MODEL_PAPER_IDENTITIES["glm-5-2"].is_open is True
    assert MODEL_PAPER_IDENTITIES["gpt-5-5"].is_open is False


def test_engine_revises_legacy_rows_in_place_with_every_metric():
    session = board_session(BOARD, {1: PAPER_A, 2: PAPER_B})
    model_a = _legacy(1, "Model A (xhigh)", "model-a-xhigh")
    gone = _legacy(1, "Gone model", "gone")
    manual = legacy_row(
        BOARD,
        1,
        "Model A (xhigh)",
        harness="Claude Code",
        methodology="Human curated.",
        metrics={ALMOST_RESOLVED_METRIC_NAME: 50},
    )
    session.add_all([model_a, gone, manual])
    session.commit()
    model_a_id = model_a.id
    entries = leaderboard_entries(
        [
            _entry("model-a-xhigh", "Model A (xhigh)", 2.5, almost_resolved=25),
            _entry("model-b", "Model B", 0.5),
        ]
    )

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)

    assert (stats.matched, stats.created, stats.changed, stats.deleted) == (
        2,
        1,
        1,
        ["Gone model (mini-SWE-agent)"],
    )
    rows = {
        (row.model_name, row.harness): row for row in session.query(Evaluation).all()
    }
    assert set(rows) == {
        ("Model A (xhigh)", HARNESS_NAME),
        ("Model A (xhigh)", "Claude Code"),
        ("Model B", HARNESS_NAME),
    }
    model_a = rows[("Model A (xhigh)", HARNESS_NAME)]
    assert (model_a.id, model_a.evaluated_on, model_a.best_metric) == (
        model_a_id,
        date(2026, 8, 2),
        PRIMARY_METRIC_NAME,
    )
    assert model_a.metrics == {
        PRIMARY_METRIC_NAME: 2.5,
        ALMOST_RESOLVED_METRIC_NAME: 25.0,
        AVERAGE_PASS_RATE_METRIC_NAME: 70.0,
    }
    assert model_a.methodology.startswith(
        f'{LEGACY_PREFIX} Official leaderboard entry "Model A (xhigh) '
        f'({HARNESS_NAME})" [upstream id model-a-xhigh]: 2.5% resolved, 25% '
        "almost resolved, 70% average hidden behavioral-test pass rate"
    )
    model_b = rows[("Model B", HARNESS_NAME)]
    assert (model_b.is_open, model_b.source_url) == (
        True,
        f"{PROGRAMBENCH_URL}run/model-b/",
    )
    assert rows[("Model A (xhigh)", "Claude Code")].metrics == {
        ALMOST_RESOLVED_METRIC_NAME: 50
    }
    assert session.query(PaperTask).count() == 2

    again = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)
    assert (again.created, again.changed, again.deleted) == (0, 0, [])


def test_retiring_a_row_keeps_only_metrics_from_other_boards():
    session = board_session(BOARD, {1: PAPER_A, 2: PAPER_B})
    session.add(
        _legacy(
            1,
            "Gone model",
            "gone",
            **{
                PRIMARY_METRIC_NAME: 1.0,
                ALMOST_RESOLVED_METRIC_NAME: 10.0,
                "Pass@1": 40.0,
            },
        )
    )
    session.commit()

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(
        leaderboard_entries([_entry("model-b", "Model B")])
    )

    assert stats.deleted == ["Gone model (mini-SWE-agent)"]
    gone = rows_by_name(session)["Gone model"]
    assert (gone.metrics, gone.best_metric) == ({"Pass@1": 40.0}, "Pass@1")


def test_undeclared_metrics_and_dry_runs_leave_rows_alone():
    session = board_session(BOARD, {1: PAPER_A, 2: PAPER_B})
    entries = leaderboard_entries([_entry("model-b", "Model B")])
    stray = replace(entries[0], extra_metrics={"Cost": 1.0})
    with pytest.raises(ValueError, match="undeclared metrics"):
        LiveLeaderboardSyncService(session, TEST_BOARD).sync([stray])

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries, commit=False)

    assert stats.created == 1
    assert session.query(Evaluation).count() == 0
