"""Parser and engine tests for the Artificial Analysis Decision Index board."""

import json
from dataclasses import replace

import pytest

from backend.models.database import Evaluation, ModelReleaseSignal, Paper, PaperTask
from backend.services.leaderboard_sync import artificial_analysis_decision as decision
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
from backend.tests.evaluation.model_evidence import add_release_evidence

PREFIX = managed_methodology_prefix("Artificial Analysis Decision Index")
LEGACY_METHODOLOGY = (
    f"{PREFIX} Artificial Analysis Decision Index v2.1 headline score; fetched "
    "2026-11-12T12:35:00+00:00. Score is stored exactly as published."
)
SITE = "https://artificialanalysis.ai/"


REVIEWED = {
    "lab_model-a": PaperIdentity(arxiv_id="2611.00001", is_open=True),
    "lab_chat-model": PaperIdentity(arxiv_id="2611.00002"),
    "lab_chat-model-low": PaperIdentity(arxiv_id="2611.00002"),
}


def _contestant(slug, name, score, kind="decisionModel", lab="Example Lab"):
    return {
        "contestantSlug": slug,
        "kind": kind,
        "isDefault": True,
        "name": name,
        "creatorName": lab,
        "indexScore": score,
        "scores": {"hleDecisionScore": 50.0},
    }


def _contestants(extra: int = 10) -> list[dict]:
    return [
        _contestant("lab_model-a", "Model A", 72.5),
        _contestant("lab_chat-model", "Chat Model (Max)", 76.0, kind="llm"),
        _contestant("lab_chat-model-low", "Chat Model (Low)", 67.0, kind="llm"),
        *[_contestant(f"lab_other-{i}", f"Other {i}", 60.0 + i) for i in range(extra)],
    ]


def _page(contestants: list[dict], version: str = "v2.1") -> str:
    chunks = [
        '0:{"decisionIndex":{"slug":"artificial-analysis-decision-index",'
        f'"name":"Artificial Analysis Decision Index {version}"}}}}\n',
        "1:" + json.dumps({"contestants": contestants}),
    ]
    scripts = "".join(
        f"<script>self.__next_f.push({json.dumps([1, chunk])})</script>"
        for chunk in chunks
    )
    return f"<html><body>{scripts}</body></html>"


@pytest.fixture(autouse=True)
def _reviewed(monkeypatch):
    monkeypatch.setattr(decision, "MODEL_PAPER_IDENTITIES", REVIEWED)


def test_parse_reads_headline_scores_and_model_pages():
    leaderboard = decision.parse_decision_index_leaderboard(_page(_contestants()))

    assert leaderboard.version == "v2.1"
    assert len(leaderboard.entries) == 13
    first, chat = leaderboard.entries[:2]
    assert (first.name, first.lab, first.score) == ("Model A", "Example Lab", 72.5)
    assert first.source_url == "https://artificialanalysis.ai/decision-models/model-a"
    assert chat.source_url == "https://artificialanalysis.ai/models/chat-model"


def test_parse_refuses_another_index_version():
    with pytest.raises(ValueError, match="v2.2, not v2.1"):
        decision.parse_decision_index_leaderboard(_page(_contestants(), version="v2.2"))


def _heading_page(contestants: list[dict], *headings: str) -> str:
    chunks = [
        "0:"
        + json.dumps([["$", "h1", None, {"children": heading}] for heading in headings])
        + "\n",
        "1:" + json.dumps({"contestants": contestants}),
    ]
    scripts = "".join(
        f"<script>self.__next_f.push({json.dumps([1, chunk])})</script>"
        for chunk in chunks
    )
    return f"<html><body>{scripts}</body></html>"


def test_parse_reads_version_from_heading_without_slug_object():
    page = _heading_page(
        _contestants(),
        "Artificial Analysis Decision Index v2.1",
        "The Artificial Analysis Decision Index v2.1. measures decisions",
    )

    assert decision.parse_decision_index_leaderboard(page).version == "v2.1"


def test_parse_refuses_conflicting_versions():
    page = _heading_page(
        _contestants(),
        "Artificial Analysis Decision Index v2.1",
        "Artificial Analysis Decision Index v2.2",
    )

    with pytest.raises(ValueError, match="several versions: v2.1,v2.2"):
        decision.parse_decision_index_leaderboard(page)


def test_parse_ignores_versions_named_in_related_article_titles():
    page = _page(_contestants()).replace(
        "</body>",
        "<script>self.__next_f.push("
        + json.dumps(
            [
                1,
                "2:"
                + json.dumps(
                    [
                        {"title": "Artificial Analysis Decision Index v1.0"},
                        {
                            "title": "Introducing the Artificial Analysis Decision Index v2"
                        },
                    ]
                )
                + "\n",
            ]
        )
        + ")</script></body>",
    )

    assert decision.parse_decision_index_leaderboard(page).version == "v2.1"


def test_parse_refuses_missing_reviewed_model():
    contestants = [c for c in _contestants() if c["contestantSlug"] != "lab_model-a"]
    contestants.append(_contestant("lab_spare", "Spare", 50.0))
    with pytest.raises(ValueError, match="missing reviewed models: lab_model-a"):
        decision.parse_decision_index_leaderboard(_page(contestants))


def test_parse_refuses_a_truncated_board():
    with pytest.raises(ValueError, match="decision models"):
        decision.parse_decision_index_leaderboard(_page(_contestants(extra=3)))


def test_parse_refuses_invalid_scores():
    contestants = _contestants()
    contestants[0]["indexScore"] = None
    with pytest.raises(TypeError, match="score is invalid: lab_model-a"):
        decision.parse_decision_index_leaderboard(_page(contestants))


BOARD = replace(
    decision.BOARD,
    identities={
        slug: ModelIdentity(
            slug,
            arxiv_id=paper.arxiv_id,
            source_url=paper.source_url,
            is_open=paper.is_open,
        )
        for slug, paper in REVIEWED.items()
    },
    min_selected=2,
)


def _session():
    session = board_session(
        decision.BOARD, {1: "2611.00001", 2: "2611.00002", 3: "2611.00003"}
    )
    session.get(Paper, 3).title = "Other 1"
    add_release_evidence(session, 3)
    session.commit()
    return session


def _sync(session, contestants=None, *, commit=True):
    entries = decision.leaderboard_entries(
        decision.parse_decision_index_leaderboard(_page(contestants or _contestants()))
    )
    return LiveLeaderboardSyncService(session, BOARD).sync(entries, commit=commit)


def _legacy(paper_id: int, model_name: str, path: str, methodology=LEGACY_METHODOLOGY):
    return legacy_row(
        BOARD,
        paper_id,
        model_name,
        metrics={decision.METRIC_NAME: 1.0},
        source_url=f"{SITE}{path}",
        methodology=methodology,
    )


def test_effort_variants_collapse_to_each_models_best():
    leaderboard = decision.parse_decision_index_leaderboard(_page(_contestants()))

    entries = {entry.key: entry for entry in decision.leaderboard_entries(leaderboard)}

    assert "lab_chat-model-low" not in entries
    chat = entries["lab_chat-model"]
    assert (chat.name, chat.value, chat.lab) == (
        "Chat Model (Max)",
        76.0,
        "Example Lab",
    )
    assert chat.source_url == f"{SITE}models/chat-model"
    assert chat.detail == "Decision Index v2.1 headline score 76"
    assert len(entries) == 12


def test_a_reviewed_setting_outranks_a_higher_unreviewed_one():
    contestants = _contestants() + [
        _contestant("lab_chat-model-xhigh", "Chat Model (xhigh)", 99.0, kind="llm")
    ]
    leaderboard = decision.parse_decision_index_leaderboard(_page(contestants))

    entries = {entry.key: entry for entry in decision.leaderboard_entries(leaderboard)}

    assert "lab_chat-model-xhigh" not in entries
    assert entries["lab_chat-model"].name == "Chat Model (Max)"


def test_board_binds_matches_collapses_retires_and_reports():
    session = _session()
    model_a = _legacy(1, "Model A", "decision-models/model-a")
    session.add_all(
        [
            model_a,
            _legacy(2, "Chat Model (Low)", "models/chat-model-low"),
            _legacy(1, "Withdrawn", "decision-models/withdrawn"),
            _legacy(1, "Manual result", "decision-models/manual", None),
        ]
    )
    session.commit()
    model_a_id = model_a.id

    first = _sync(session)
    second = _sync(session)

    assert (first.created, first.changed) == (2, 1)
    assert first.deleted == ["Chat Model (Low)", "Withdrawn"]
    assert first.auto_matched == ["Other 1"]
    assert (second.created, second.changed, second.deleted) == (0, 0, [])
    rows = rows_by_name(session)
    assert set(rows) == {"Model A", "Chat Model (Max)", "Other 1", "Manual result"}
    assert rows["Model A"].id == model_a_id
    assert rows["Model A"].metrics == {decision.METRIC_NAME: 72.5}
    assert "Decision Index v2.1 headline score 72.5" in rows["Model A"].methodology
    chat = rows["Chat Model (Max)"]
    assert (chat.paper_id, chat.is_open) == (2, False)
    assert chat.source_url == f"{SITE}models/chat-model"
    assert rows["Other 1"].paper_id == 3
    assert rows["Manual result"].methodology is None
    signals = {signal.model_name for signal in session.query(ModelReleaseSignal)}
    assert "Other 0" in signals
    assert "Other 1" not in signals
    assert {tag.paper_id for tag in session.query(PaperTask)} == {1, 2, 3}


def test_unmatched_contestant_keeps_its_rows_paper():
    session = _session()
    _sync(session)
    session.get(Paper, 3).title = "An unrelated paper"
    session.commit()

    stats = _sync(session)

    assert stats.kept_paper == ["Other 1"]
    assert stats.deleted == []
    assert "Other 1" not in stats.unreviewed
    row = session.query(Evaluation).filter(Evaluation.model_name == "Other 1").one()
    assert row.paper_id == 3
    signals = {signal.model_name for signal in session.query(ModelReleaseSignal)}
    assert "Other 1" not in signals


def test_dry_run_rolls_back():
    session = _session()

    stats = _sync(session, commit=False)

    assert stats.created == 3
    assert session.query(Evaluation).count() == 0


def test_board_is_registered_with_the_reviewed_map():
    assert decision.BOARD in BOARD_SYNCS["sync_artificial_analysis"].boards
    assert decision.BOARD.identities["nace_drex-v2-0"].arxiv_id == "2611.07854"
    assert (decision.BOARD.keep_row_paper, decision.BOARD.adopt_unmanaged) == (
        True,
        False,
    )
