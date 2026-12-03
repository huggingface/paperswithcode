"""Contract and engine tests for the official MMTEB v2 API sync."""

import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from backend.models.database import (
    Evaluation,
    HfArtifact,
    ModelReleaseSignal,
    Paper,
    PaperHfArtifact,
)
from backend.services.leaderboard_sync import mmteb as mmteb_sync_service
from backend.services.leaderboard_sync.boards import BOARD_SYNCS
from backend.services.leaderboard_sync.model_matching import MatchedModel
from backend.services.leaderboard_sync.engine import (
    LeaderboardEntry,
    LiveLeaderboardSyncService,
)
from backend.services.leaderboard_sync.mmteb import (
    BENCHMARK_NAME,
    BOARD,
    MMTEB_API_URL,
    MmtebEntry,
    fetch_mmteb,
    fetch_mmteb_leaderboard,
    leaderboard_entries,
    parse_mmteb_leaderboard,
    resolver,
)
from backend.tests.evaluation.live_board_db import (
    board_session,
    legacy_row,
    rows_by_name,
)
from backend.tests.evaluation.model_evidence import add_release_evidence

sqlite3.register_adapter(list, json.dumps)

METRIC = BOARD.metric
FILLERS = {100 + index: f"2502.{100 + index:05d}" for index in range(10)}
LEGACY_HEAD = (
    "Managed by the Papers with Code MMTEB v2 live sync. "
    "MTEB(Multilingual, v2) meanTask × 100; official API Borda rank 3; "
    "fetched 2026-11-01T12:00:00+00:00. Only models with an unambiguous "
    "local arXiv paper are synchronized."
)


def _api_row(index: int) -> dict:
    arxiv_id = f"2501.{index:05d}"
    return {
        "rank": index + 1,
        "model": {
            "name": f"example/model-{index}",
            "url": f"https://huggingface.co/example/model-{index}",
            "citation": (
                "@misc{model, eprint={" + arxiv_id + "}, archivePrefix={arXiv}}"
            ),
            "totalParamsB": 1.5,
            "openWeights": True,
        },
        "meanTask": 0.7,
        "scoresByTaskType": {"Retrieval": 0.8, "Reranking": 0.6},
    }


def _payload(row_count: int = 100) -> dict:
    return {
        "benchmarkName": BENCHMARK_NAME,
        "taskTypes": ["Retrieval", "Reranking"],
        "tasks": ["ExampleRetrieval", "ExampleReranking"],
        "tasksMeta": [],
        "rows": [_api_row(index) for index in range(row_count)],
        "aggregations": ["mean_task", "mean_task_type", "task_types"],
        "showZeroShot": True,
    }


def _entry(
    model_name: str,
    arxiv_ids: tuple[str, ...] = (),
    *,
    organization: str = "example",
    mean_task: float | None = 0.72,
    is_open: bool = True,
) -> MmtebEntry:
    url = f"https://huggingface.co/{organization}/{model_name}"
    return MmtebEntry(
        model_name=model_name,
        model_url=url,
        api_rank=1,
        mean_task=mean_task,
        arxiv_ids=arxiv_ids,
        total_params=1_500_000_000,
        is_open=is_open,
        hf_model_url=url,
        organization=organization,
    )


def _fillers() -> list[MmtebEntry]:
    return [_entry(f"filler-{paper_id}", (key,)) for paper_id, key in FILLERS.items()]


def _session():
    return board_session(
        BOARD,
        {
            1: "2501.00001",
            2: "2501.00002",
            3: "2501.00003",
            4: "https://huggingface.co/example/external",
            **FILLERS,
        },
    )


def _sync(session, parsed: list[MmtebEntry], *, commit: bool = True):
    board = replace(BOARD, resolve=resolver(parsed))
    return LiveLeaderboardSyncService(session, board).sync(
        leaderboard_entries(parsed), commit=commit
    )


def _link_artifact(session, paper_id: int, repo_id: str) -> None:
    artifact = HfArtifact(
        kind="model", repo_id=repo_id, url=f"https://huggingface.co/{repo_id}"
    )
    session.add(artifact)
    session.flush()
    session.add(PaperHfArtifact(paper_id=paper_id, hf_artifact_id=artifact.id))


def test_parse_and_fetch_official_mmteb_api_contract():
    payload = _payload()

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == MMTEB_API_URL
        return httpx.Response(200, json=payload)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        entries = fetch_mmteb_leaderboard(client)
        [(board, published)] = fetch_mmteb(client)

    assert len(entries) == 100
    assert entries[0].model_name == "model-0"
    assert entries[0].organization == "example"
    assert entries[0].arxiv_ids == ("2501.00000",)
    assert entries[0].total_params == 1_500_000_000
    assert entries[0].hf_model_url == "https://huggingface.co/example/model-0"
    assert entries[0].mean_task == 0.7
    assert board.resolve is not None
    assert (board.dataset_slug, board.metric) == ("mmteb-v2", "MMTEB Score")
    assert len(published) == 100
    first = published[0]
    assert (first.name, first.value, first.lab) == ("model-0", 70.0, "example")
    assert (first.num_parameters, first.is_open, first.hf_model_url) == (
        1_500_000_000,
        True,
        "https://huggingface.co/example/model-0",
    )
    assert first.detail == "official API Borda rank 1"


def test_fetch_refuses_a_payload_with_too_few_scored_rows():
    payload = _payload()
    for row in payload["rows"][24:]:
        row["meanTask"] = None

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(RuntimeError, match="only 24 scored rows"):
            fetch_mmteb(client)


def test_parser_fails_closed_on_wrong_benchmark_or_truncated_payload():
    payload = _payload()
    payload["benchmarkName"] = "MTEB(English, v2)"
    with pytest.raises(ValueError, match="benchmark name"):
        parse_mmteb_leaderboard(payload)

    with pytest.raises(ValueError, match="expected at least"):
        parse_mmteb_leaderboard(_payload(5))


def test_parser_skips_experiments():
    payload = _payload()
    payload["rows"][0]["experiments"] = None
    payload["rows"][1]["experiments"] = {}
    experiment = {
        **_api_row(0),
        "meanTask": 0.99,
        "experiments": {"vector_type": "single_vector", "embed_dim": 1024},
    }
    payload["rows"].insert(0, experiment)
    payload["rows"].append({**_api_row(100), "experiments": {"normalize": False}})

    entries = parse_mmteb_leaderboard(payload)

    assert len(entries) == 100
    by_name = {entry.model_name: entry for entry in entries}
    assert by_name["model-0"].mean_task == 0.7
    assert "model-1" in by_name
    assert "model-100" not in by_name


def test_parser_counts_only_default_rows_toward_the_truncation_guard():
    payload = _payload(99)
    payload["rows"].append({**_api_row(99), "experiments": {"normalize": False}})

    with pytest.raises(ValueError, match="99 default rows"):
        parse_mmteb_leaderboard(payload)


def test_parser_keeps_one_row_for_a_model_listed_twice():
    payload = _payload()
    unscored = {**_api_row(3), "meanTask": None}
    payload["rows"].insert(3, unscored)
    payload["rows"].append({**_api_row(7), "meanTask": None})

    entries = parse_mmteb_leaderboard(payload)

    assert len(entries) == 100
    by_name = {entry.model_name: entry for entry in entries}
    assert by_name["model-3"].mean_task is not None
    assert by_name["model-7"].mean_task is not None

    payload["rows"].append(_api_row(9))
    with pytest.raises(ValueError, match="model-9 twice with scores"):
        parse_mmteb_leaderboard(payload)


def test_unscored_entries_are_not_published():
    parsed = [_entry("alpha", ("2501.00001",)), _entry("blank", mean_task=None)]

    assert [entry.name for entry in leaderboard_entries(parsed)] == ["alpha"]


def test_single_cited_paper_binds_and_the_sync_is_idempotent():
    session = _session()
    parsed = [_entry("alpha", ("2501.00001",), is_open=False), *_fillers()]

    first = _sync(session, parsed)

    assert (first.matched, first.created) == (11, 11)
    row = rows_by_name(session)["alpha"]
    assert row.paper_id == 1
    assert row.metrics == {METRIC: 72.0}
    assert row.best_metric == METRIC
    assert (row.num_parameters, row.is_open) == (1_500_000_000, False)
    assert row.hf_model_url == "https://huggingface.co/example/alpha"
    assert row.methodology.startswith(BOARD.managed_prefix)
    assert BOARD.protocol in row.methodology
    assert session.get(Paper, 1).hf_models == ["https://huggingface.co/example/alpha"]

    second = _sync(session, parsed)

    assert (second.created, second.changed, second.deleted) == (0, 0, [])
    assert session.query(Evaluation).count() == 11
    assert session.get(Paper, 1).hf_models == ["https://huggingface.co/example/alpha"]


def test_legacy_rows_are_revised_in_place_and_unlisted_ones_retire():
    session = _session()
    session.add_all(
        [
            legacy_row(
                BOARD,
                1,
                "alpha",
                methodology=LEGACY_HEAD,
                metrics={METRIC: 70.0},
                source_url=MMTEB_API_URL,
            ),
            legacy_row(
                BOARD,
                2,
                "retired-model",
                methodology=LEGACY_HEAD,
                metrics={METRIC: 65.0},
            ),
            legacy_row(
                BOARD,
                1,
                "manual",
                methodology="Human curated",
                metrics={METRIC: 60.0},
            ),
        ]
    )
    session.commit()
    legacy_id = rows_by_name(session)["alpha"].id
    parsed = [_entry("alpha", ("2501.00001",)), *_fillers()]

    stats = _sync(session, parsed)

    assert (stats.created, stats.changed) == (10, 1)
    assert stats.deleted == ["retired-model"]
    rows = rows_by_name(session)
    assert "retired-model" not in rows
    assert rows["alpha"].id == legacy_id
    assert rows["alpha"].metrics == {METRIC: 72.0}
    assert rows["alpha"].methodology.startswith(
        f'{BOARD.managed_prefix} Official leaderboard entry "alpha"'
    )
    assert rows["alpha"].num_parameters == 1_500_000_000
    assert (rows["manual"].methodology, rows["manual"].metrics) == (
        "Human curated",
        {METRIC: 60.0},
    )

    again = _sync(session, parsed)

    assert (again.created, again.changed, again.deleted) == (0, 0, [])
    assert rows_by_name(session)["alpha"].id == legacy_id


def test_several_cited_papers_resolve_by_override_or_hub_link(monkeypatch):
    session = _session()
    monkeypatch.setattr(
        mmteb_sync_service, "MODEL_ARXIV_OVERRIDES", {"gamma": "2501.00003"}
    )
    _link_artifact(session, 2, "example/beta")
    session.get(Paper, 3).hf_models = ["https://huggingface.co/example/listed"]
    session.commit()
    cited = ("2501.00002", "2501.00003")
    parsed = [
        _entry("gamma", cited),
        _entry("beta", cited),
        _entry("listed", cited),
        _entry("ambiguous", cited),
        *_fillers(),
    ]

    stats = _sync(session, parsed)

    rows = rows_by_name(session)
    assert rows["gamma"].paper_id == 3
    assert rows["beta"].paper_id == 2
    assert rows["listed"].paper_id == 3
    assert "ambiguous" not in rows
    assert stats.unreviewed == ["ambiguous"]
    assert session.query(ModelReleaseSignal).count() == 0
    assert session.get(Paper, 3).hf_models == [
        "https://huggingface.co/example/listed",
        "https://huggingface.co/example/gamma",
    ]


def test_ambiguous_citations_are_not_matched_by_name():
    session = _session()
    session.add(
        Paper(
            id=5,
            title="Twin-Embed: Multilingual Embeddings",
            source="external",
            source_url="https://example.com/twin-embed",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 5)
    session.commit()
    parsed = [_entry("Twin-Embed", ("2501.00002", "2501.00003")), *_fillers()]

    stats = _sync(session, parsed)

    assert stats.unreviewed == ["Twin-Embed"]
    assert "Twin-Embed" not in rows_by_name(session)
    assert session.query(ModelReleaseSignal).count() == 0


def test_unknown_models_match_announcements_or_become_radar_signals():
    session = _session()
    session.add(
        Paper(
            id=5,
            title="Nova-Embed-2: Scaling Multilingual Embeddings",
            source="external",
            source_url="https://example.com/nova-embed-2",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 5)
    session.commit()
    parsed = [
        _entry("alpha", ("2501.00001",)),
        _entry("Nova-Embed-2", organization="nova"),
        _entry("ghost-embed", ("2501.99999",), organization="ghost-lab"),
        *_fillers(),
    ]

    stats = _sync(session, parsed)

    assert "Nova-Embed-2" in stats.auto_matched
    assert stats.unreviewed == ["ghost-embed"]
    row = session.query(Evaluation).filter(Evaluation.paper_id == 5).one()
    assert row.model_name == "Nova-Embed-2"
    assert (row.is_open, row.num_parameters) == (True, 1_500_000_000)
    assert row.hf_model_url == "https://huggingface.co/nova/Nova-Embed-2"
    assert row.methodology.startswith(BOARD.managed_prefix)
    signal = session.query(ModelReleaseSignal).one()
    assert (signal.lab, signal.model_name) == ("ghost-lab", "ghost-embed")

    second = _sync(session, parsed)

    assert (second.created, second.changed, second.deleted) == (0, 0, [])
    assert session.query(Evaluation).count() == 12
    assert session.query(ModelReleaseSignal).one().sightings == 2


def test_dry_run_rolls_back_evaluation_and_paper_changes():
    session = _session()
    parsed = [_entry("alpha", ("2501.00001",)), *_fillers()]

    stats = _sync(session, parsed, commit=False)

    assert stats.created == 11
    assert session.query(Evaluation).count() == 0
    assert session.get(Paper, 1).hf_models in (None, [])


def test_coverage_guard_refuses_too_few_resolved_rows():
    session = _session()
    parsed = [*_fillers()[:9], *(_entry(f"no-paper-{i}") for i in range(90))]

    with pytest.raises(RuntimeError, match="resolved only 9 arXiv-backed rows"):
        _sync(session, parsed)

    assert session.query(Evaluation).count() == 0
    assert session.get(Paper, 100).hf_models in (None, [])


def test_coverage_guard_refuses_losing_half_the_managed_rows():
    session = _session()
    session.add_all(
        legacy_row(
            BOARD,
            1,
            f"old-{index}",
            methodology=LEGACY_HEAD,
            metrics={METRIC: 70.0},
        )
        for index in range(30)
    )
    session.commit()
    parsed = [*_fillers(), _entry("alpha", ("2501.00001",))]

    with pytest.raises(RuntimeError, match="would publish 11 rows against 30"):
        _sync(session, parsed)

    assert session.query(Evaluation).count() == 30
    assert all(
        row.methodology == LEGACY_HEAD for row in session.query(Evaluation).all()
    )


def test_board_sync_is_registered_as_a_feed():
    sync = BOARD_SYNCS["sync_mmteb_overall"]

    assert sync.boards == (BOARD,)
    assert sync.feeds == (fetch_mmteb,)
    assert (BOARD.task_slug, BOARD.dataset_slug) == ("embedding-models", "mmteb-v2")


def test_cron_lane_argument_names_the_job(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(".github/workflows").resolve()))
    from scripts.utils import live_leaderboard_job as job

    ran: list[tuple[str, bool]] = []

    class StubJob:
        def __init__(self, name: str, *, dry_run: bool = False):
            self.name, self.dry_run = name, dry_run

        def execute(self) -> bool:
            ran.append((self.name, self.dry_run))
            return True

    monkeypatch.setattr("sys.argv", ["sync_mmteb.py", "overall", "--dry-run"])
    assert job.main("sync_mmteb", "doc", StubJob, lanes=("overall",)) == 0
    assert ran == [("sync_mmteb_overall", True)]
    assert ran[0][0] in BOARD_SYNCS

    monkeypatch.setattr("sys.argv", ["sync_mmteb.py", "v9"])
    with pytest.raises(SystemExit):
        job.main("sync_mmteb", "doc", StubJob, lanes=("overall",))


def test_a_model_whose_cited_paper_changes_moves_its_row():
    """The engine moves a managed row to the entry's new paper, keeping its id."""
    session = board_session(
        mmteb_sync_service.BOARD, {1: "2601.00001", 2: "2601.00002"}
    )
    papers = {"alpha": 1}

    def resolve(_db, entries):
        return {
            entry.key: MatchedModel(papers[entry.key], entry.name, True)
            for entry in entries
        }

    board = replace(mmteb_sync_service.BOARD, resolve=resolve)
    entries = [LeaderboardEntry("alpha", 70.0, "rank 1")]
    LiveLeaderboardSyncService(session, board).sync(entries)
    row_id = session.query(Evaluation).one().id
    papers["alpha"] = 2

    stats = LiveLeaderboardSyncService(session, board).sync(entries)

    row = session.query(Evaluation).one()
    assert (row.id, row.paper_id, stats.moved) == (row_id, 2, ["alpha"])


def test_a_stale_copy_is_retired_when_the_new_paper_already_has_the_row():
    """When the entry's new paper already holds a managed row for it, that
    row publishes the entry and the copy on the old paper is retired."""
    session = board_session(
        mmteb_sync_service.BOARD, {1: "2601.00001", 2: "2601.00002"}
    )
    papers = {"alpha": 1}

    def resolve(_db, entries):
        return {
            entry.key: MatchedModel(papers[entry.key], entry.name, True)
            for entry in entries
        }

    board = replace(mmteb_sync_service.BOARD, resolve=resolve)
    entries = [LeaderboardEntry("alpha", 70.0, "rank 1")]
    LiveLeaderboardSyncService(session, board).sync(entries)
    old = session.query(Evaluation).one()
    session.add(
        Evaluation(
            paper_id=2,
            task_id=old.task_id,
            dataset_id=old.dataset_id,
            model_name="alpha",
            methodology=old.methodology,
            metrics={"MMTEB Score": 60.0},
            best_metric="MMTEB Score",
        )
    )
    session.commit()
    papers["alpha"] = 2

    stats = LiveLeaderboardSyncService(session, board).sync(entries)

    row = session.query(Evaluation).one()
    assert (row.paper_id, row.metrics) == (2, {"MMTEB Score": 70.0})
    assert stats.deleted == ["alpha"]
