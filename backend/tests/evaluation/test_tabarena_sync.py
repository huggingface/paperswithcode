"""Parser, fetch and engine tests for the living TabArena board."""

from dataclasses import replace
from datetime import date
from io import StringIO

import httpx
import pandas as pd
import pytest

from backend.models.database import Evaluation, ModelReleaseSignal, Paper, PaperTask
from backend.services.leaderboard_sync.engine import LiveLeaderboardSyncService
from backend.services.leaderboard_sync.tabarena import (
    BOARD,
    EXPECTED_COLUMNS,
    METRIC_NAME,
    MODEL_IDENTITIES,
    TABARENA_CSV_URL,
    TabArenaEntry,
    fetch_tabarena,
    leaderboard_entries,
    parse_tabarena_leaderboard,
)
from backend.tests.evaluation.live_board_db import (
    board_session,
    legacy_row,
    rows_by_name,
)
from backend.tests.evaluation.model_evidence import add_release_evidence

LEGACY_PREFIX = "Managed by the Papers with Code TabArena live sync."
TEST_BOARD = replace(BOARD, min_selected=1)
TABPFN_URL = "https://github.com/PriorLabs/TabPFN"


def _csv(row_count: int = 50, *, positions: list[int] | None = None) -> str:
    positions = positions or list(range(row_count))
    rows = []
    for index in range(row_count):
        rows.append(
            {
                "#": positions[index],
                "Type": "🧠⚡",
                "TypeName": "Foundation Model",
                "Model": f"[Model-{index} (default)](https://arxiv.org/abs/2601.{index:05d})",
                "Elo [⬆️]": 1800 - index,
                "Elo 95% CI": "+50/-40",
                "Score [⬆️]": 0.9 - index / 1000,
                "Rank [⬇️]": index + 1,
                "Harmonic Rank [⬇️]": index + 0.5,
                "Improvability (%) [⬇️]": index / 10,
                "Median Train Time (s/1K) [⬇️]": index + 0.1,
                "Median Predict Time (s/1K) [⬇️]": index + 0.01,
                "Verified": "✔️",
                "Imputed (%) [⬇️]": 0,
                "Imputed": False,
                "Hardware": "GPU",
                "MethodClass": "model",
                "Tags": "",
            }
        )
    return pd.DataFrame(rows, columns=EXPECTED_COLUMNS).to_csv(index=False)


def _entry(name: str, url: str, position: int, elo: float) -> TabArenaEntry:
    return TabArenaEntry(
        model_name=name,
        model_url=url,
        position=position,
        elo=elo,
        elo_ci="+50/-40",
        score=0.5,
        average_rank=2.0,
        harmonic_rank=1.5,
        improvability_pct=5.0,
        median_train_time=1.0,
        median_predict_time=0.1,
        verified=True,
        imputed_pct=0,
        hardware="GPU",
        tags=(),
    )


def test_parse_and_fetch_public_leaderboard_contract():
    csv_text = _csv()

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == TABARENA_CSV_URL
        return httpx.Response(200, text=csv_text)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        entries = fetch_tabarena(client)
    assert len(entries) == 50
    first = entries[0]
    assert (first.name, first.value, first.model.name) == (
        "Model-0 (default)",
        1800,
        "Model-0",
    )
    assert first.detail == (
        "Elo 1800 (95% CI +50/-40; normalized score 0.9; average rank 1; "
        "imputed 0%; verified yes)"
    )


def test_parser_accepts_current_optional_metadata_columns():
    frame = pd.read_csv(StringIO(_csv()))
    frame["Commercial"] = False
    frame["License"] = "MIT"
    frame["FitsAtPredict"] = True
    frame = frame[list(reversed(frame.columns))]

    entries = parse_tabarena_leaderboard(frame.to_csv(index=False))

    assert len(entries) == 50
    assert entries[0].model_name == "Model-0 (default)"


def test_parser_rejects_missing_required_score_column():
    frame = pd.read_csv(StringIO(_csv())).drop(columns=["Elo [⬆️]"])
    with pytest.raises(ValueError, match="columns"):
        parse_tabarena_leaderboard(frame.to_csv(index=False))


def test_parser_rejects_truncated_or_noncontiguous_data():
    with pytest.raises(ValueError, match="expected 50-200"):
        parse_tabarena_leaderboard(_csv(10))
    positions = list(range(50))
    positions[-1] = 51
    with pytest.raises(ValueError, match="contiguous"):
        parse_tabarena_leaderboard(_csv(positions=positions))


def _session():
    return board_session(BOARD, {1: MODEL_IDENTITIES["TabPFN-3.5 (default)"].arxiv_id})


def _legacy(name: str, elo: float = 1500.0) -> Evaluation:
    return legacy_row(
        BOARD,
        1,
        name,
        methodology=(
            f"{LEGACY_PREFIX} Canonical default Space view: models only. Upstream "
            "position 3; fetched 2026-11-01T00:00:00+00:00."
        ),
        metrics={METRIC_NAME: elo},
        is_open=True,
        evaluated_on=date(2026, 11, 1),
    )


def test_every_variant_of_a_reviewed_model_shares_its_paper():
    variants = [f"TabPFN-3.5 ({v})" for v in ("default", "tuned", "tuned + ensembled")]
    identities = {MODEL_IDENTITIES[name] for name in variants}
    assert {i.model_name for i in identities} == set(variants)
    assert {i.arxiv_id for i in identities} == {"2609.17895"}


def test_engine_adopts_legacy_rows_and_leaves_hand_imported_rows_alone():
    session = _session()
    default = _legacy("TabPFN-3.5 (default)")
    gone = _legacy("TabPFN-3.5 (tuned)")
    snapshot = legacy_row(
        BOARD,
        1,
        "TabPFN-3.5 (paper)",
        methodology="Paper-reported snapshot.",
        metrics={METRIC_NAME: 2000},
    )
    session.add_all([default, gone, snapshot])
    session.commit()
    default_id = default.id
    entries = leaderboard_entries(
        [
            _entry("TabPFN-3.5 (default)", TABPFN_URL, 0, 1620.0),
            _entry("TabPFN-3.5 (tuned + ensembled)", TABPFN_URL, 1, 1650.0),
        ]
    )

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)

    assert (stats.matched, stats.created, stats.adopted) == (2, 1, 0)
    assert stats.deleted == ["TabPFN-3.5 (tuned)"]
    rows = session.query(Evaluation).order_by(Evaluation.id).all()
    assert [(r.model_name, r.metrics[METRIC_NAME]) for r in rows] == [
        ("TabPFN-3.5 (default)", 1620.0),
        ("TabPFN-3.5 (paper)", 2000),
        ("TabPFN-3.5 (tuned + ensembled)", 1650.0),
    ]
    assert rows[0].id == default_id
    assert rows[0].evaluated_on == date(2026, 11, 1)
    assert rows[1].methodology == "Paper-reported snapshot."
    assert rows[2].methodology.endswith(BOARD.protocol)
    assert session.query(PaperTask).one().paper_id == 1

    second = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)
    assert (second.created, second.changed, second.deleted) == (0, 0, [])


def test_current_unmatched_model_keeps_its_legacy_row():
    session = _session()
    session.add(_legacy("Mystery (default)"))
    session.commit()

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(
        leaderboard_entries(
            [
                _entry("TabPFN-3.5 (default)", TABPFN_URL, 0, 1620.0),
                _entry("Mystery (default)", "https://example.com/m", 1, 1600.0),
            ]
        )
    )

    assert stats.unreviewed == ["Mystery (default)"]
    assert stats.deleted == []
    assert rows_by_name(session)["Mystery (default)"].metrics == {METRIC_NAME: 1500.0}


def test_causilo_1_5_is_left_to_its_paper_reported_row():
    session = _session()
    session.add(
        Paper(
            id=3,
            title="Causilo 1.5 Technical Report",
            arxiv_id="2612.08668",
            source="arxiv",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 3)
    session.commit()
    entries = leaderboard_entries(
        [
            _entry("TabPFN-3.5 (default)", TABPFN_URL, 0, 1720.0),
            _entry(
                "Causilo 1.5 (default)", "https://github.com/nums-ai/causilo", 1, 2022
            ),
        ]
    )

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)

    assert stats.excluded == 1
    assert session.query(Evaluation).filter(Evaluation.paper_id == 3).count() == 0


def test_unknown_models_match_by_bare_name_or_become_radar_signals():
    session = _session()
    session.add(
        Paper(
            id=3,
            title="Lumen: A Tabular Foundation Model",
            arxiv_id="2611.00001",
            source="arxiv",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 3)
    session.commit()
    lumen_url = "https://github.com/lumen-lab/lumen"
    seldon_url = "https://huggingface.co/Neuralk-AI/seldon"
    entries = leaderboard_entries(
        [
            _entry("TabPFN-3.5 (default)", TABPFN_URL, 0, 1720.0),
            _entry("Lumen (tuned + ensembled)", lumen_url, 1, 1700),
            _entry("Lumen (default)", lumen_url, 2, 1650),
            _entry("Seldon (default)", seldon_url, 3, 1600),
        ]
    )

    stats = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)

    assert stats.auto_matched == ["Lumen (tuned + ensembled)", "Lumen (default)"]
    assert stats.unreviewed == ["Seldon (default)"]
    rows = session.query(Evaluation).filter(Evaluation.paper_id == 3).all()
    assert {row.model_name: row.metrics for row in rows} == {
        "Lumen (tuned + ensembled)": {METRIC_NAME: 1700},
        "Lumen (default)": {METRIC_NAME: 1650},
    }
    signal = session.query(ModelReleaseSignal).one()
    assert (signal.lab, signal.model_name) == ("Neuralk-AI", "Seldon")

    second = LiveLeaderboardSyncService(session, TEST_BOARD).sync(entries)
    assert (second.created, second.changed) == (0, 0)
    assert session.query(Evaluation).filter(Evaluation.paper_id == 3).count() == 2
