"""Parser and engine tests for the TALENT, MulTaBench and STRABLE boards."""

import json
from dataclasses import replace

import httpx
import pytest

from backend.models.database import Evaluation
from backend.services.leaderboard_sync import tabular_benchmarks as tb
from backend.services.leaderboard_sync.engine import LiveLeaderboardSyncService
from backend.tests.evaluation.live_board_db import DATASET_ID, board_session

MT_HEADER = "tier,task,modality,entry,model,encoding,elo,datasets"
CAUSILO_15 = "2612.08668"


def _talent(count: int = 30, **view) -> tuple[str, str]:
    records = [
        {"model_id": "causilo_1_5", "value": 1945.63, "evaluated_datasets": 300},
        {"model_id": "dummy", "value": 880.8, "evaluated_datasets": 300},
        {"model_id": "partial", "value": 1999.0, "evaluated_datasets": 299},
    ]
    records += [
        {"model_id": f"m{i}", "value": 1500 - i, "evaluated_datasets": 300}
        for i in range(count - len(records))
    ]
    base = {
        "benchmark_id": "talent-300",
        "task": "all",
        "metric_id": "elo",
        "dataset_count": 300,
        "records": records,
    }
    views = [base | view, base | {"task": "regression"}]
    models = [{"id": r["model_id"], "display_name": r["model_id"]} for r in records]
    return json.dumps({"views": views}), json.dumps({"models": models})


def _multabench() -> tuple[str, str]:
    lines = [MT_HEADER]
    for modality in ("text", "image"):
        lines += [
            f"core,all,{modality},Causilo 1.5 (CASE),Causilo 1.5,case,2245.97,20",
            f"core,all,{modality},Causilo 1.5 (TAR-S),Causilo 1.5,tar,2100,20",
            f"core,all,{modality},Causilo 1.5 (Gap),Causilo 1.5,gap,2900,19",
            f"core,regression,{modality},Causilo 1.5 (X),Causilo 1.5,x,2800,20",
        ]
        lines += [
            f"core,all,{modality},M{i} (S),M{i},s,{1500 - i},20" for i in range(50)
        ]
    models = ["model,developer,logo,link"]
    models += ["Causilo 1.5,Nums AI,x.png,https://arxiv.org/abs/2609.22866"]
    models += [f"M{i},Lab,x.png,https://github.com/owner/m{i}" for i in range(50)]
    return "\n".join(lines), "\n".join(models)


def _strable(folds: int = 324, expected: int = 324, score: float = 0.8373) -> str:
    def pipeline(learner, encoder, both):
        return {
            "id": f"{encoder}+{learner}",
            "enc": encoder,
            "lrn": learner,
            "variant": "default",
            "both": both,
        }

    pipelines = [
        pipeline("Causilo 1.5", "Tf-Idf", [0.8096, 1.0, 324, 324, 0.77]),
        pipeline("Causilo 1.5", "TILE", [score, 22.5, folds, expected, 0.79]),
        pipeline("BoostICL", "Tf-Idf", None),
    ]
    pipelines += [pipeline(f"M{i}", "", [0.5, 1.0, 324, 324, 0.5]) for i in range(50)]
    return json.dumps({"version": "v0.1.40", "pipelines": pipelines})


def test_boards_map_their_upstream_leaders():
    talent = tb.TALENT_IDENTITIES["tabpoint"]
    assert talent.source_url == "https://github.com/rgklab/tabpoint"
    assert tb.MULTABENCH_IDENTITIES["TabPOINT"] == talent
    plus = tb.STRABLE_IDENTITIES["TabPFN-4-Plus"]
    assert plus.source_url == tb.STRABLE_IDENTITIES["TabPFN-4"].source_url
    assert not plus.is_open


def test_talent_reads_the_overall_view_and_skips_incomplete_models():
    entries = {entry.key: entry for entry in tb.parse_talent(*_talent())}
    assert entries["causilo_1_5"].value == 1945.6
    assert "partial" not in entries
    assert len(entries) == 29


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"dataset_count": 45}, "covers 45 datasets"),
        ({"metric_id": "sgm"}, "0 overall Elo views"),
    ],
)
def test_talent_rejects_a_changed_view(change, message):
    with pytest.raises(ValueError, match=message):
        tb.parse_talent(*_talent(**change))


def test_multabench_keeps_each_models_best_complete_encoder_setup():
    boards = tb.parse_multabench(*_multabench())
    assert set(boards) == {"multabench-text", "multabench-image"}
    for entries in boards.values():
        by_name = {entry.name: entry for entry in entries}
        assert len(by_name) == len(entries) == 51
        assert by_name["Causilo 1.5"].value == 2246.0
        assert "Causilo 1.5 (CASE)" in by_name["Causilo 1.5"].detail
        assert by_name["M0"].lab == "owner"


def test_strable_keeps_the_best_complete_pipeline():
    entries = {entry.name: entry for entry in tb.parse_strable(_strable())}
    assert entries["Causilo 1.5"].value == 0.8373
    assert "TILE" in entries["Causilo 1.5"].detail
    assert "end-to-end" in entries["M0"].detail
    assert "BoostICL" not in entries

    partial = {e.name: e for e in tb.parse_strable(_strable(folds=323))}
    assert partial["Causilo 1.5"].value == 0.8096


@pytest.mark.parametrize("change", [{"expected": 400}, {"score": 1.2}])
def test_strable_rejects_a_changed_protocol_or_scale(change):
    with pytest.raises(ValueError, match="STRABLE"):
        tb.parse_strable(_strable(**change))


def test_feeds_publish_every_board_and_attribute_causilo_1_5_to_its_own_paper():
    talent_views, talent_models = _talent()
    leaderboards, models = _multabench()
    bodies = {
        "views.json": talent_views,
        "models.json": talent_models,
        "leaderboards.csv": leaderboards,
        "models.csv": models,
        "results.json": _strable(),
    }
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200, text=bodies[request.url.path.rsplit("/", 1)[-1]]
        )
    )
    with httpx.Client(transport=transport) as client:
        published = [
            item
            for feed in (tb.fetch_talent, tb.fetch_multabench, tb.fetch_strable)
            for item in feed(client)
        ]
    assert tuple(board for board, _ in published) == tb.BOARDS

    session = board_session(tb.BOARDS, {1: CAUSILO_15})
    for board, entries in published:
        stats = LiveLeaderboardSyncService(
            session, replace(board, min_selected=1)
        ).sync(entries)
        assert stats.created == 1
        again = LiveLeaderboardSyncService(
            session, replace(board, min_selected=1)
        ).sync(entries)
        assert (again.created, again.changed) == (0, 0)
    rows = session.query(Evaluation).order_by(Evaluation.dataset_id).all()
    assert [(row.dataset_id - DATASET_ID, row.metrics) for row in rows] == [
        (0, {"Elo": 1945.6}),
        (1, {"Elo": 2246.0}),
        (2, {"Elo": 2246.0}),
        (3, {"Median Score": 0.8373}),
    ]
    assert {row.paper_id for row in rows} == {1}
