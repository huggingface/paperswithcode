"""Parser, fetch and engine tests for the living DeepSWE board."""

from dataclasses import replace
from datetime import UTC, date, datetime

import httpx
import pytest

from backend.models.database import Evaluation, ModelRelease, ModelReleaseSignal, Paper
from backend.services.leaderboard_sync.deepswe import (
    BOARD,
    DEEPSWE_ENDPOINT,
    DEEPSWE_SOURCE_URL,
    HARNESS_NAME,
    METRIC_NAME,
    MODEL_PAPER_IDENTITIES,
    DeepSweEntry,
    DeepSweLeaderboard,
    fetch_deepswe,
    leaderboard_entries,
    parse_deepswe_leaderboard,
)
from backend.services.leaderboard_sync.engine import LiveLeaderboardSyncService
from backend.tests.evaluation.live_board_db import (
    board_session,
    legacy_row,
    rows_by_name,
)

LEGACY_PREFIX = "Managed by the Papers with Code DeepSWE live sync."
TEST_BOARD = replace(BOARD, min_selected=1)
OPUS_5 = MODEL_PAPER_IDENTITIES["claude-opus-5"].source_url
GENERATED = datetime(2026, 8, 13, 16, 11, tzinfo=UTC)


def _payload() -> dict:
    rows = []
    for rank in range(40):
        model = f"model-{rank % 15}"
        rows.append(
            {
                "model": model,
                "harness": "mini-swe-agent",
                "reasoning_effort": "max" if rank < 15 else "high",
                "config": f"config-{rank}",
                "pass_at_1": 0.75 - rank / 100,
                "ci_half": 0.02,
                "n_attempted": 452,
                "n_tasks_attempted": 113,
                "n_runs": 4,
                "mean_cost_usd": 2.5,
                "mean_output_tokens": 50_000,
                "mean_agent_steps": 80,
                "provider": f"lab-{rank % 15}",
            }
        )
    return {
        "generated_at": "2026-08-13T16:11:55.708636+00:00",
        "n_tasks_in_set": 113,
        "rows": rows,
    }


def _entry(
    model: str,
    score: float,
    *,
    effort: str = "max",
    provider: str = "",
) -> DeepSweEntry:
    return DeepSweEntry(
        model=model,
        harness="mini-swe-agent",
        reasoning_effort=effort,
        config=f"{model}-{effort}",
        pass_at_1=score,
        ci_half=0.025,
        n_attempted=452,
        n_tasks_attempted=113,
        n_runs=4,
        mean_cost_usd=2.5,
        mean_output_tokens=50_000,
        mean_agent_steps=80,
        provider=provider,
    )


def _session():
    return board_session(BOARD, {1: OPUS_5, 2: "2607.24653"})


def _leaderboard(*entries: DeepSweEntry) -> list:
    return leaderboard_entries(
        DeepSweLeaderboard(generated_at=GENERATED, n_tasks=113, entries=list(entries))
    )


def _legacy(paper_id: int, name: str, upstream_model: str) -> Evaluation:
    return legacy_row(
        BOARD,
        paper_id,
        name,
        harness=HARNESS_NAME,
        methodology=(
            f"{LEGACY_PREFIX} upstream_model={upstream_model}; DeepSWE v1.1 best "
            "configuration; upstream generated 2026-07-01T00:00:00+00:00."
        ),
        metrics={METRIC_NAME: 60.0},
        evaluated_on=date(2026, 7, 1),
    )


def test_fetch_keeps_each_models_best_configuration():
    payload = _payload()

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == DEEPSWE_ENDPOINT
        return httpx.Response(200, json=payload)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        entries = fetch_deepswe(client)

    assert len(entries) == 15
    first = entries[0]
    assert (first.name, first.value, first.harness) == (
        "model-0 (max)",
        75.0,
        HARNESS_NAME,
    )
    assert (first.key, first.model.name, first.lab) == ("model-0", "model-0", "lab-0")
    assert first.evaluated_on == date(2026, 8, 13)
    assert first.detail.startswith("Pass@1 75.00% for the best configuration")


def test_parser_rejects_truncated_duplicate_or_wrong_harness_data():
    payload = _payload()
    payload["rows"] = payload["rows"][:10]
    with pytest.raises(ValueError, match="expected 40-100"):
        parse_deepswe_leaderboard(payload)

    payload = _payload()
    payload["rows"][1]["config"] = payload["rows"][0]["config"]
    with pytest.raises(ValueError, match="duplicate configs"):
        parse_deepswe_leaderboard(payload)

    payload = _payload()
    payload["rows"][0]["harness"] = "unknown-agent"
    with pytest.raises(ValueError, match="harness is invalid"):
        parse_deepswe_leaderboard(payload)


def test_every_reviewed_model_has_a_display_name():
    assert len(MODEL_PAPER_IDENTITIES) == 28
    assert MODEL_PAPER_IDENTITIES["claude-opus-5"].model_name == "Claude Opus 5"


def test_engine_adopts_legacy_rows_and_follows_the_best_configuration():
    session = _session()
    opus = _legacy(1, "Claude Opus 5 (max)", "claude-opus-5")
    gone = _legacy(1, "Old managed model", "gone-model")
    manual = legacy_row(
        BOARD,
        1,
        "Manual model",
        methodology="Human curated.",
        metrics={METRIC_NAME: 10},
    )
    session.add_all([opus, gone, manual])
    session.commit()
    opus_id = opus.id

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(
        _leaderboard(_entry("claude-opus-5", 0.7365), _entry("kimi-k3", 0.6851))
    )

    assert (stats.matched, stats.created, stats.deleted) == (
        2,
        1,
        ["Old managed model (MiniSWE-Agent)"],
    )
    rows = rows_by_name(session)
    assert set(rows) == {"Claude Opus 5 (max)", "Kimi K3 (max)", "Manual model"}
    opus = rows["Claude Opus 5 (max)"]
    assert (opus.id, opus.metrics, opus.evaluated_on) == (
        opus_id,
        {METRIC_NAME: 73.65},
        date(2026, 8, 13),
    )
    assert '"Claude Opus 5 (max) (MiniSWE-Agent)" [upstream id claude-opus-5]: ' in (
        opus.methodology
    )
    assert rows["Kimi K3 (max)"].is_open is True
    assert rows["Manual model"].methodology == "Human curated."

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(
        _leaderboard(
            _entry("claude-opus-5", 0.75, effort="xhigh"), _entry("kimi-k3", 0.6851)
        )
    )

    assert (stats.created, stats.renamed, stats.deleted) == (0, 1, [])
    rows = rows_by_name(session)
    assert rows["Claude Opus 5 (xhigh)"].id == opus_id
    assert rows["Claude Opus 5 (xhigh)"].metrics == {METRIC_NAME: 75.0}


def test_current_model_with_missing_paper_keeps_its_legacy_row():
    session = board_session(BOARD, {2: "2607.24653"})
    session.add(_legacy(2, "Claude Opus 5 (max)", "claude-opus-5"))
    session.commit()

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(
        _leaderboard(_entry("claude-opus-5", 0.7365), _entry("kimi-k3", 0.6851))
    )

    assert stats.missing_papers == ["Claude Opus 5 (max) (MiniSWE-Agent)"]
    assert stats.deleted == []
    assert rows_by_name(session)["Claude Opus 5 (max)"].metrics == {METRIC_NAME: 60.0}


def test_unreviewed_models_match_a_model_release_or_become_signals():
    session = _session()
    session.add_all(
        [
            Paper(
                id=3,
                title="Introducing GPT-6.2 Terra",
                source="external",
                source_url="https://openai.com/index/introducing-gpt-6-2-terra",
                version="v1",
                is_latest_version=True,
            ),
            ModelRelease(
                id=1,
                paper_id=3,
                canonical_name="GPT-6.2 Terra",
                publisher="OpenAI",
                aliases=[],
                is_open=False,
            ),
        ]
    )
    session.commit()
    entries = _leaderboard(
        _entry("claude-opus-5", 0.7365),
        _entry("gpt-6-2-terra", 0.75, effort="high", provider="openai"),
        _entry("nova-2", 0.5, provider="newlab"),
    )

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)

    assert stats.auto_matched == ["gpt-6-2-terra (high) (MiniSWE-Agent)"]
    assert stats.unreviewed == ["nova-2 (max) (MiniSWE-Agent)"]
    terra = rows_by_name(session)["gpt-6-2-terra (high)"]
    assert (terra.paper_id, terra.is_open) == (3, False)
    signal = session.query(ModelReleaseSignal).one()
    assert (signal.lab, signal.model_name) == ("newlab", "nova-2")
    assert signal.lead_url == DEEPSWE_SOURCE_URL

    second = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)
    assert (second.created, second.changed) == (0, 0)
    assert session.query(ModelReleaseSignal).one().sightings == 2


def test_percent_scores_rank_with_paper_native_results():
    session = _session()
    native = legacy_row(
        BOARD,
        1,
        "Paper-native result",
        harness=HARNESS_NAME,
        methodology="Paper table.",
        metrics={METRIC_NAME: 80.0},
    )
    session.add(native)
    session.commit()

    LiveLeaderboardSyncService(session, TEST_BOARD).sync(
        _leaderboard(_entry("kimi-k3", 0.6851))
    )

    imported = rows_by_name(session)["Kimi K3 (max)"]
    assert (native.best_rank, imported.best_rank) == (1, 2)
