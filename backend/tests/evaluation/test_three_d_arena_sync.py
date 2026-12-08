"""Parser, fetch, CRON and engine tests for the living 3D Arena board."""

from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from backend.models.database import Evaluation, ModelReleaseSignal, Paper, PaperTask
from backend.services.leaderboard_sync.boards import BOARD_SYNCS
from backend.services.leaderboard_sync.engine import LiveLeaderboardSyncService
from backend.services.leaderboard_sync.three_d_arena import (
    ARENA_ENDPOINT,
    BOARD,
    METRIC_NAME,
    MODEL_IDENTITIES,
    ArenaEntry,
    fetch_3d_arena,
    fetch_arena_leaderboard,
    leaderboard_entries,
    parse_arena_leaderboard,
)
from backend.tests.evaluation.live_board_db import (
    board_session,
    legacy_row,
    rows_by_name,
)
from backend.tests.evaluation.model_evidence import add_release_evidence

LEGACY_PREFIX = "Managed by the Papers with Code 3D Arena live sync."
TEST_BOARD = replace(BOARD, min_selected=1)


def _public_payload() -> list[dict]:
    return [
        {
            "name": f"Model-{rank}",
            "rank": str(rank),
            "score": 1500 - rank,
            "votes": rank * 10,
            "open_source": rank % 2 == 0,
        }
        for rank in range(1, 16)
    ]


def test_parse_and_fetch_public_leaderboard_contract():
    payload = _public_payload()

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == ARENA_ENDPOINT
        return httpx.Response(200, json=payload)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        entries = fetch_arena_leaderboard(client)
    assert entries[0] == ArenaEntry("Model-1", 1, 1499, 10, False)
    assert entries[-1].rank == 15


def test_fetch_retries_429_then_succeeds():
    payload = _public_payload()
    calls = {"n": 0}
    delays: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "1.5"})
        return httpx.Response(200, json=payload)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        entries = fetch_arena_leaderboard(client, sleep=delays.append)

    assert calls["n"] == 2
    assert delays == [1.5]
    assert entries[0].name == "Model-1"


def test_fetch_does_not_retry_client_errors():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(400)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(httpx.HTTPStatusError):
            fetch_arena_leaderboard(client, sleep=lambda _delay: None)

    assert calls["n"] == 1


def test_fetch_raises_after_retry_budget():
    calls = {"n": 0}
    delays: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(429)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(httpx.HTTPStatusError):
            fetch_arena_leaderboard(client, sleep=delays.append)

    assert calls["n"] == 4
    assert delays == [2.0, 4.0, 8.0]


def test_fetch_3d_arena_returns_engine_entries():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_public_payload())

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        entries = fetch_3d_arena(client)
    assert (entries[0].name, entries[0].value, entries[0].lab) == (
        "Model-1",
        1499,
        "Model-1",
    )
    assert entries[0].detail == "Elo 1499 from 10 votes"


def _arena_job(monkeypatch, error: httpx.HTTPStatusError):
    monkeypatch.syspath_prepend(str(Path(".github/workflows").resolve()))
    from scripts.utils import live_leaderboard_job as job

    def fail(_client):
        raise error

    monkeypatch.setitem(
        BOARD_SYNCS, "sync_3d_arena", replace(BOARD_SYNCS["sync_3d_arena"], fetch=fail)
    )
    monkeypatch.setattr(
        job,
        "db_manager",
        SimpleNamespace(session_local=lambda: pytest.fail("session opened")),
    )
    return job.LiveLeaderboardJob("sync_3d_arena", dry_run=True)


def _status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", ARENA_ENDPOINT)
    return httpx.HTTPStatusError(
        "error", request=request, response=httpx.Response(status, request=request)
    )


def test_cron_skips_run_when_space_stays_rate_limited(monkeypatch):
    assert _arena_job(monkeypatch, _status_error(429)).execute() is True


def test_cron_fails_on_other_http_errors(monkeypatch):
    assert _arena_job(monkeypatch, _status_error(503)).execute() is False


def test_parser_rejects_truncated_or_noncontiguous_data():
    with pytest.raises(ValueError, match="expected 15-100"):
        parse_arena_leaderboard([])
    payload = [
        {
            "name": f"Model-{rank}",
            "rank": rank + (1 if rank == 15 else 0),
            "score": 1500 - rank,
            "votes": rank,
            "open_source": True,
        }
        for rank in range(1, 16)
    ]
    with pytest.raises(ValueError, match="contiguous"):
        parse_arena_leaderboard(payload)


def test_parser_skips_unranked_rows():
    payload = _public_payload()
    payload.append(
        {
            "name": "BLIP-3D",
            "rank": None,
            "score": 1500,
            "votes": 3,
            "open_source": True,
        }
    )

    entries = parse_arena_leaderboard(payload)

    assert [entry.rank for entry in entries] == list(range(1, 16))
    assert "BLIP-3D" not in {entry.name for entry in entries}


def test_parser_counts_only_ranked_rows_against_the_size_guard():
    short = _public_payload()[:14]
    short.append({**_public_payload()[0], "name": "Unranked", "rank": None})
    with pytest.raises(ValueError, match="14 ranked rows; expected 15-100"):
        parse_arena_leaderboard(short)
    unranked = [{**row, "rank": None} for row in _public_payload()]
    with pytest.raises(ValueError, match="0 ranked rows; expected 15-100"):
        parse_arena_leaderboard(unranked)


def test_parser_still_rejects_malformed_ranks():
    payload = _public_payload()
    payload[0]["rank"] = "first"
    with pytest.raises(ValueError, match="rank is invalid for Model-1"):
        parse_arena_leaderboard(payload)


def _session():
    return board_session(BOARD, {1: "2412.01506", 2: "2404.07191"})


def _legacy(paper_id: int, name: str, **fields) -> Evaluation:
    return legacy_row(
        BOARD,
        paper_id,
        name,
        methodology=f"{LEGACY_PREFIX} Upstream rank 3; 40 votes; fetched x.",
        metrics={METRIC_NAME: 1200},
        is_open=True,
        evaluated_on=date(2026, 8, 1),
        **fields,
    )


def test_engine_adopts_legacy_rows_in_place_and_retires_dropped_models():
    session = _session()
    trellis = _legacy(1, "TRELLIS")
    gone = _legacy(1, "GoneModel")
    manual = legacy_row(
        BOARD, 1, "Manual row", methodology="Human curated", metrics={METRIC_NAME: 2000}
    )
    session.add_all([trellis, gone, manual])
    session.commit()
    trellis_id = trellis.id
    entries = leaderboard_entries(
        [
            ArenaEntry("TRELLIS", 1, 1400, 5000, True),
            ArenaEntry("InstantMesh", 2, 1300, 9000, True),
            ArenaEntry("Unmatched Product", 3, 1250, 100, False),
        ]
    )

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)

    assert (stats.matched, stats.created, stats.deleted) == (2, 1, ["GoneModel"])
    assert stats.unreviewed == ["Unmatched Product"]
    rows = rows_by_name(session)
    assert set(rows) == {"TRELLIS", "InstantMesh", "Manual row"}
    assert rows["TRELLIS"].id == trellis_id
    assert rows["TRELLIS"].metrics == {METRIC_NAME: 1400}
    assert rows["TRELLIS"].evaluated_on == date(2026, 8, 1)
    assert rows["TRELLIS"].methodology == (
        f'{LEGACY_PREFIX} Official leaderboard entry "TRELLIS": Elo 1400 from '
        f"5000 votes, listed at {BOARD.url}. {BOARD.protocol}"
    )
    assert rows["Manual row"].methodology == "Human curated"
    assert [r.best_rank for r in (rows["Manual row"], rows["TRELLIS"])] == [1, 2]
    assert {pt.paper_id for pt in session.query(PaperTask)} == {1, 2}

    second = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)
    assert (second.created, second.changed, second.deleted) == (0, 0, [])
    assert session.query(Evaluation).count() == 3


def test_reviewer_notes_survive_later_runs():
    session = _session()
    entries = leaderboard_entries([ArenaEntry("TRELLIS", 1, 1400, 5000, True)])
    LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)
    row = session.query(Evaluation).one()
    row.methodology += " Reviewer note."
    session.commit()

    LiveLeaderboardSyncService(session, TEST_BOARD).sync(
        leaderboard_entries([ArenaEntry("TRELLIS", 1, 1410, 5100, True)])
    )

    assert row.methodology.endswith(f"{BOARD.protocol} Reviewer note.")
    assert row.metrics == {METRIC_NAME: 1410}


def test_current_model_with_missing_paper_keeps_its_legacy_row():
    session = _session()
    session.add(_legacy(1, "Pixal3D"))
    session.commit()

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(
        leaderboard_entries(
            [
                ArenaEntry("TRELLIS", 1, 1400, 5000, True),
                ArenaEntry("Pixal3D", 2, 1300, 20, True),
            ]
        )
    )

    assert stats.missing_papers == ["Pixal3D"]
    assert stats.deleted == []
    assert session.query(Evaluation).filter_by(model_name="Pixal3D").count() == 1


def test_unilat3d_variants_resolve_to_the_unilat3d_paper():
    assert MODEL_IDENTITIES["UniLat3D-3DGS"].arxiv_id == "2509.25079"
    assert MODEL_IDENTITIES["UniLat3D-Mesh"].arxiv_id == "2509.25079"


def test_unknown_models_match_announcements_or_become_radar_signals():
    session = _session()
    session.add(
        Paper(
            id=3,
            title="Meshy-7: Production-Ready 3D Generation",
            source="external",
            source_url="https://example.com/meshy-7",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 3)
    session.commit()
    entries = leaderboard_entries(
        [
            ArenaEntry("TRELLIS", 1, 1450, 5000, True),
            ArenaEntry("Meshy-7", 2, 1400, 500, False),
            ArenaEntry("PicGen3D", 3, 1300, 400, False),
        ]
    )

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)

    assert stats.auto_matched == ["Meshy-7"]
    assert stats.unreviewed == ["PicGen3D"]
    row = session.query(Evaluation).filter(Evaluation.paper_id == 3).one()
    assert (row.model_name, row.metrics) == ("Meshy-7", {METRIC_NAME: 1400})
    signal = session.query(ModelReleaseSignal).one()
    assert (signal.lab, signal.model_name) == ("PicGen3D", "PicGen3D")
