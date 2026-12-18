"""Validation and ownership tests for the ARC Prize leaderboard sync."""

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from backend.models.database import (
    Base,
    Dataset,
    Evaluation,
    HfArtifact,
    Metric,
    ModelProviderAlias,
    ModelRelease,
    ModelReleaseArtifact,
    ModelReleaseSignal,
    Paper,
    PaperHfArtifact,
    PaperTask,
    Task,
    TaskDataset,
    TaskDatasetMetric,
)
from backend.services.leaderboard_sync.arc_prize import (
    ARC_PRIZE_SOURCE_URL,
    BOARDS,
    LEGACY_METHODOLOGY_PREFIX,
    VERSION_CONFIGS,
    ArcPrizeEntry,
    ArcPrizeSnapshot,
    VersionConfig,
    _entry_identity,
    _model_name,
    leaderboard_board,
    parse_arc_prize_leaderboard,
)
from backend.services.leaderboard_sync.boards import BOARD_SYNCS
from backend.services.leaderboard_sync.ownership import managed_methodology_prefix
from backend.services.leaderboard_sync.engine import LiveLeaderboardSyncService
from backend.tests.evaluation.model_evidence import add_release_evidence


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_element, _compiler, **_kw):
    return "INTEGER"


@compiles(ARRAY, "sqlite")
@compiles(JSONB, "sqlite")
@compiles(TSVECTOR, "sqlite")
def _compile_postgres_types_sqlite(_element, _compiler, **_kw):
    return "JSON"


def _session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine,
        tables=[
            Paper.__table__,
            Task.__table__,
            Dataset.__table__,
            Metric.__table__,
            TaskDataset.__table__,
            TaskDatasetMetric.__table__,
            Evaluation.__table__,
            PaperTask.__table__,
            HfArtifact.__table__,
            PaperHfArtifact.__table__,
            ModelRelease.__table__,
            ModelReleaseArtifact.__table__,
            ModelProviderAlias.__table__,
            ModelReleaseSignal.__table__,
        ],
    )
    session = Session(engine)
    task = Task(id=21, name="Reasoning", slug="reasoning")
    accuracy = Metric(id=1, name="Accuracy", direction="higher_is_better")
    rhae = Metric(id=2, name="RHAE", direction="higher_is_better")
    datasets = [
        Dataset(id=67, name="ARC-AGI", slug="arc-agi"),
        Dataset(id=68, name="ARC-AGI-2", slug="arc-agi-2"),
        Dataset(id=1631, name="ARC-AGI-3", slug="arc-agi-3"),
    ]
    session.add_all([task, accuracy, rhae, *datasets])
    for dataset in datasets:
        metric = rhae if dataset.slug == "arc-agi-3" else accuracy
        session.add(TaskDataset(task_id=task.id, dataset_id=dataset.id))
        session.add(
            TaskDatasetMetric(
                task_id=task.id,
                dataset_id=dataset.id,
                metric_id=metric.id,
            )
        )
    session.add_all(
        [
            Paper(
                id=1,
                title="Claude Fable 5 and Mythos 5",
                source="external",
                source_url="https://www.anthropic.com/news/claude-fable-5-mythos-5",
                version="v1",
                is_latest_version=True,
            ),
            Paper(
                id=2,
                title="Kimi K3",
                arxiv_id="2607.24653",
                source="arxiv",
                version="v1",
                is_latest_version=True,
            ),
        ]
    )
    session.commit()
    return session


def _snapshot(version: str, entries: list[ArcPrizeEntry]) -> ArcPrizeSnapshot:
    return ArcPrizeSnapshot(
        version=version,
        generated_at=datetime(2026, 8, 13, 23, 42, tzinfo=UTC),
        entries=tuple(entries),
    )


def _entry(
    version: str,
    model_id: str,
    group: str,
    name: str,
    score: float,
) -> ArcPrizeEntry:
    return ArcPrizeEntry(version, model_id, group, name, score, f"/results/{model_id}")


def test_parser_validates_contract_and_converts_scores_to_percent():
    config = VersionConfig(
        "test",
        "https://example.test/leaderboard.json",
        "test_private",
        "ARC-Test",
        "arc-test",
        "Accuracy",
        2,
        3,
    )
    payload = {
        "version": "test",
        "generatedAt": "2026-08-13T23:42:30.422Z",
        "evaluations": [
            {
                "modelId": f"model-{index}",
                "modelGroup": "example",
                "modelDisplayName": f"Model {index}",
                "modelType": "CoT",
                "providerDisplayName": "Example Lab",
                "datasetId": "test_private",
                "datasetDisplayName": "ARC-Test",
                "score": 0.25 + index / 10,
                "resultsUrl": f"/results/model-{index}",
                "display": True,
            }
            for index in range(2)
        ],
    }

    snapshot = parse_arc_prize_leaderboard(payload, config)

    assert snapshot.version == "test"
    assert snapshot.entries[0].score == 25
    assert snapshot.entries[0].model_type == "CoT"
    assert snapshot.entries[0].provider == "Example Lab"
    assert snapshot.generated_at.tzinfo == UTC

    payload["evaluations"][1]["modelId"] = "model-0"
    with pytest.raises(ValueError, match="duplicate modelId"):
        parse_arc_prize_leaderboard(payload, config)


def test_parser_rejects_truncation_wrong_dataset_and_invalid_scores():
    config = VersionConfig(
        "test",
        "https://example.test",
        "expected",
        "ARC-Test",
        "arc-test",
        "Accuracy",
        1,
        2,
    )
    with pytest.raises(ValueError, match="expected 1-2"):
        parse_arc_prize_leaderboard(
            {
                "version": "test",
                "generatedAt": "2026-08-13T00:00:00Z",
                "evaluations": [],
            },
            config,
        )
    row = {
        "modelId": "model",
        "modelGroup": "group",
        "modelDisplayName": "Model",
        "datasetId": "wrong",
        "datasetDisplayName": "ARC-Test",
        "score": 0.5,
        "resultsUrl": "",
        "display": True,
    }
    payload = {
        "version": "test",
        "generatedAt": "2026-08-13T00:00:00Z",
        "evaluations": [row],
    }
    with pytest.raises(ValueError, match="datasetId"):
        parse_arc_prize_leaderboard(payload, config)
    row["datasetId"] = "expected"
    row["score"] = 1.1
    with pytest.raises(ValueError, match="outside 0-1"):
        parse_arc_prize_leaderboard(payload, config)


def test_parser_skips_kaggle_competition_rows_and_rejects_other_result_urls():
    config = VersionConfig(
        "test",
        "https://example.test",
        "expected",
        "ARC-Test",
        "arc-test",
        "Accuracy",
        1,
        3,
    )
    model = {
        "modelId": "model",
        "modelGroup": "group",
        "modelDisplayName": "Model",
        "modelType": "CoT",
        "datasetId": "expected",
        "datasetDisplayName": "ARC-Test",
        "score": 0.5,
        "resultsUrl": "/results/model",
        "display": True,
    }
    winner = {
        **model,
        "modelId": "fields-model-2026",
        "datasetId": "test_Private_Eval",
        "datasetDisplayName": "ARC-Test Private",
        "modelGroup": "Kaggle",
        "modelDisplayName": "Yi-Chia Chen @ Fields Model",
        "modelType": "Custom",
        "score": 0.9125,
        "resultsUrl": "/competitions/2026#arc-agi-2-winners",
    }
    writeup = {
        **winner,
        "modelId": "tufa-labs-2026",
        "modelDisplayName": "Tufa Labs",
        "score": 0.7256,
        "resultsUrl": (
            "https://www.kaggle.com/competitions/arc-prize-2026-arc-agi-3/"
            "writeups/general-approaches-now-beat-domain-specific-tricks"
        ),
    }
    payload = {
        "version": "test",
        "generatedAt": "2026-12-04T23:23:47.831Z",
        "evaluations": [winner, writeup, model],
    }

    snapshot = parse_arc_prize_leaderboard(payload, config)

    assert [entry.model_id for entry in snapshot.entries] == ["model"]
    writeup["resultsUrl"] = "https://www.kaggle.com/models/tufa-labs"
    with pytest.raises(ValueError, match="resultsUrl is invalid"):
        parse_arc_prize_leaderboard(payload, config)
    writeup["resultsUrl"] = "/competitions/2026#arc-agi-3-winners"
    winner["resultsUrl"] = "/leaderboard/fields-model-2026"
    with pytest.raises(ValueError, match="resultsUrl is invalid"):
        parse_arc_prize_leaderboard(payload, config)
    winner["resultsUrl"] = "/results/fields-model-2026"
    with pytest.raises(ValueError, match="datasetId is invalid"):
        parse_arc_prize_leaderboard(payload, config)


def test_v3_parser_accepts_leaderboard_growth_past_one_hundred_rows():
    config = VERSION_CONFIGS["v3"]
    payload = {
        "version": "v3",
        "generatedAt": "2026-10-15T16:00:00Z",
        "evaluations": [
            {
                "modelId": f"model-{index}",
                "modelGroup": "example",
                "modelDisplayName": f"Model {index}",
                "datasetId": config.upstream_dataset_id,
                "datasetDisplayName": config.dataset_name,
                "score": 0.01,
                "resultsUrl": "",
                "display": True,
            }
            for index in range(102)
        ],
    }

    assert len(parse_arc_prize_leaderboard(payload, config).entries) == 102


@pytest.mark.parametrize(
    ("group", "identity_key"),
    [
        (
            "anthropic-claude-opus-5-5",
            "source:https://www.anthropic.com/claude-opus-5-5",
        ),
        (
            "openai-gpt-6-1-sol",
            "source:https://openai.com/index/introducing-gpt-6-1-sol/",
        ),
        ("openai-gpt-6-astra", "source:https://openai.com/index/gpt-6-astra/"),
        (
            "openai-gpt-6-luna",
            "source:https://openai.com/index/introducing-gpt-6-sol-and-luna/",
        ),
        ("deepseek-v4-1-flash", "arxiv:2609.19969"),
        ("deepseek-v4-1-flash-1017", "arxiv:2609.19969"),
        ("deepseek-v4-pro-0813", "arxiv:2606.19348"),
        (
            "anthropic-claude-sonnet-5-5",
            "source:https://www.anthropic.com/claude-sonnet-5-5",
        ),
        (
            "alibaba-qwen3-8-27b",
            "source:https://huggingface.co/Qwen/Qwen3.8-27B",
        ),
        ("anthropic-claude-sonnet-5-5-provider-adapter", None),
        ("zai-glm-5-3-flash", "source:https://z.ai/blog/glm-5.3-flash"),
        ("openai-gpt-6-astra-provider-adapter", None),
    ],
)
def test_reviewed_model_groups_resolve_to_release_papers(group, identity_key):
    entry = _entry("v1", f"{group}-high", group, group, 0.5)
    identity = _entry_identity(entry)
    assert (identity.key if identity else None) == identity_key


def _model_entry(
    version: str,
    model_id: str,
    name: str,
    score: float,
    *,
    model_type: str = "CoT",
    provider: str = "Anthropic",
) -> ArcPrizeEntry:
    return ArcPrizeEntry(
        version, model_id, f"{model_id}-group", name, score, None, model_type, provider
    )


@pytest.mark.parametrize(
    ("entry", "model_name"),
    [
        (_model_entry("v1", "a", "GPT-5.1 (Thinking, High)", 1), "GPT-5.1"),
        (
            _model_entry("v1", "b", "Claude Haiku 4.5 (Thinking 16K)", 1),
            "Claude Haiku 4.5",
        ),
        (_model_entry("v1", "c", "o3-mini (Low)", 1), "o3-mini"),
        (
            _model_entry("v1", "d", "Gemini 2.5 Flash (Preview) (Thinking 1K)", 1),
            "Gemini 2.5 Flash (Preview)",
        ),
        (
            _model_entry("v1", "e", "Grok 4 (Fast Reasoning)", 1),
            "Grok 4 (Fast Reasoning)",
        ),
        (_model_entry("v1", "f", "GPT-4.1", 1, model_type="Base LLM"), "GPT-4.1"),
        (
            _model_entry(
                "v3",
                "gpt-6-sol-high-provider-adapter",
                "GPT-6 Sol - Provider Adapter (High)",
                1,
            ),
            None,
        ),
        (
            _model_entry("v1", "g", "Grok 4 (Refinement)", 1, model_type="Refinement"),
            None,
        ),
        (
            _model_entry(
                "v1", "h", "o3-preview (Low)", 1, model_type="CoT + Synthesis"
            ),
            None,
        ),
        (_model_entry("v1", "i", "Human Panel", 1, model_type=None), None),
    ],
)
def test_only_single_model_rows_are_routed_under_their_model_name(entry, model_name):
    assert _model_name(entry) == model_name


MANAGED_PREFIX = managed_methodology_prefix("ARC Prize")
FABLE = "https://www.anthropic.com/news/claude-fable-5-mythos-5"


def _sync(session, snapshots, *, commit: bool = True) -> dict:
    results = {}
    for snapshot in snapshots:
        board, entries = leaderboard_board(snapshot)
        results[snapshot.version] = LiveLeaderboardSyncService(
            session, replace(board, min_selected=0)
        ).sync(entries, commit=commit)
    return results


def _row(paper_id: int, dataset_id: int, name: str, methodology: str, value):
    return Evaluation(
        paper_id=paper_id,
        task_id=21,
        dataset_id=dataset_id,
        model_name=name,
        methodology=methodology,
        metrics={"Accuracy": value},
        best_metric="Accuracy",
        source_url=ARC_PRIZE_SOURCE_URL,
        external=True,
    )


def _legacy_managed(paper_id: int, dataset_id: int, name: str, model_id: str, value):
    return _row(
        paper_id,
        dataset_id,
        name,
        f"{MANAGED_PREFIX} identity=source:{FABLE}; version=v2; "
        f"upstream_model_id={model_id}; generated=2026-08-01T00:00:00+00:00; "
        "fetched=2026-08-01T00:00:00+00:00. Strongest mapped configuration for "
        "this release.",
        value,
    )


def test_one_row_per_release_adopts_legacy_and_yields_to_stronger_hand_rows():
    session = _session()
    legacy = _row(1, 67, "Legacy Fable", f"{LEGACY_METHODOLOGY_PREFIX}: old", 80)
    session.add_all(
        [
            legacy,
            _row(2, 68, "Verified Kimi", "Human curated stronger result", 55),
            _legacy_managed(1, 68, "Stale managed row", "fable-old", 20),
        ]
    )
    session.commit()
    legacy_id = legacy.id
    snapshots = [
        _snapshot(
            "v1",
            [
                _entry(
                    "v1", "fable-high", "anthropic-claude-fable-5", "Fable High", 90
                ),
                _entry("v1", "fable-low", "anthropic-claude-fable-5", "Fable Low", 70),
            ],
        ),
        _snapshot("v2", [_entry("v2", "kimi", "moonshot-kimi-k3", "Kimi K3", 50)]),
        _snapshot(
            "v3",
            [_entry("v3", "fable-v3", "anthropic-claude-fable-5", "Fable V3", 10)],
        ),
    ]

    stats = _sync(session, snapshots)

    assert (stats["v1"].adopted, stats["v1"].matched) == (1, 1)
    assert stats["v2"].suppressed == ["Kimi K3"]
    assert stats["v2"].deleted == ["Stale managed row"]
    assert stats["v3"].created == 1
    rows = {row.dataset_id: row for row in session.query(Evaluation).all()}
    assert set(rows) == {67, 68, 1631}
    fable_v1 = rows[67]
    assert (fable_v1.id, fable_v1.model_name, fable_v1.metrics) == (
        legacy_id,
        "Fable High",
        {"Accuracy": 90.0},
    )
    assert fable_v1.methodology.startswith(MANAGED_PREFIX)
    assert "Legacy" not in fable_v1.methodology
    assert fable_v1.source_url == "https://arcprize.org/results/fable-high"
    assert fable_v1.evaluated_on == date(2026, 8, 13)
    assert rows[68].model_name == "Verified Kimi"
    assert rows[1631].metrics == {"RHAE": 10.0}

    second = _sync(session, snapshots)
    assert [(s.created, s.changed, s.deleted) for s in second.values()] == [
        (0, 0, []),
        (0, 0, []),
        (0, 0, []),
    ]


def test_a_stronger_legacy_row_is_kept_and_a_new_best_config_renames_the_row():
    session = _session()
    session.add(_row(1, 67, "Legacy Fable", f"{LEGACY_METHODOLOGY_PREFIX}: old", 95))
    session.add(_legacy_managed(1, 68, "Fable Low", "fable-low", 30))
    session.commit()
    managed_id = session.query(Evaluation).filter_by(dataset_id=68).one().id
    snapshots = [
        _snapshot(
            "v1",
            [_entry("v1", "fable-high", "anthropic-claude-fable-5", "Fable High", 90)],
        ),
        _snapshot(
            "v2",
            [
                _entry("v2", "fable-low", "anthropic-claude-fable-5", "Fable Low", 30),
                _entry("v2", "fable-max", "anthropic-claude-fable-5", "Fable Max", 45),
            ],
        ),
        _snapshot("v3", []),
    ]

    stats = _sync(session, snapshots)

    assert stats["v1"].suppressed == ["Fable High"]
    legacy = session.query(Evaluation).filter_by(dataset_id=67).one()
    assert (legacy.model_name, legacy.metrics) == ("Legacy Fable", {"Accuracy": 95})
    assert stats["v2"].renamed == 1
    row = session.query(Evaluation).filter_by(dataset_id=68).one()
    assert (row.id, row.model_name, row.metrics) == (
        managed_id,
        "Fable Max",
        {"Accuracy": 45.0},
    )


def test_a_stronger_hand_row_retires_the_managed_row_and_missing_papers_keep_theirs():
    session = _session()
    snapshots = [
        _snapshot(
            "v1",
            [
                _entry(
                    "v1", "fable-high", "anthropic-claude-fable-5", "Fable High", 60
                ),
                _entry("v1", "kimi", "moonshot-kimi-k3", "Kimi K3", 40),
            ],
        ),
        _snapshot("v2", []),
        _snapshot("v3", []),
    ]
    _sync(session, snapshots)
    assert session.query(Evaluation).count() == 2
    session.add(_row(1, 67, "Fable (paper table)", "Human curated", 60))
    session.get(Paper, 2).is_latest_version = False
    session.commit()

    stats = _sync(session, snapshots)["v1"]

    assert stats.suppressed == ["Fable High"]
    assert stats.missing_papers == ["Kimi K3"]
    names = {row.model_name for row in session.query(Evaluation).all()}
    assert names == {"Fable (paper table)", "Kimi K3"}


def test_unknown_models_match_announcements_or_become_radar_signals():
    session = _session()
    session.add(
        Paper(
            id=3,
            title="Introducing Claude Haiku 4.5",
            source="external",
            source_url="https://www.anthropic.com/news/claude-haiku-4-5",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 3)
    session.commit()
    snapshots = [
        _snapshot(
            "v1",
            [
                _model_entry("v1", "haiku-16k", "Claude Haiku 4.5 (Thinking 16K)", 40),
                _model_entry("v1", "haiku-1k", "Claude Haiku 4.5 (Thinking 1K)", 20),
                _model_entry(
                    "v1",
                    "nemotron-high",
                    "Nemotron 3.5 Super VL (High)",
                    30,
                    provider="NVIDIA",
                ),
                _model_entry(
                    "v1",
                    "gpt-6-sol-high-provider-adapter",
                    "GPT-6 Sol - Provider Adapter (High)",
                    50,
                    provider="OpenAI",
                ),
            ],
        ),
        _snapshot(
            "v2",
            [
                _model_entry(
                    "v2",
                    "jeremy",
                    "Grok 4 (Refinement)",
                    30,
                    model_type="Refinement",
                    provider="J. Berman",
                )
            ],
        ),
        _snapshot("v3", []),
    ]

    stats = _sync(session, snapshots)

    v1 = stats["v1"]
    assert v1.auto_matched == [
        "Claude Haiku 4.5 (Thinking 16K)",
        "Claude Haiku 4.5 (Thinking 1K)",
    ]
    assert v1.unreviewed == ["Nemotron 3.5 Super VL (High)"]
    assert (v1.excluded, stats["v2"].excluded) == (1, 1)
    row = session.query(Evaluation).one()
    assert (row.paper_id, row.dataset_id) == (3, 67)
    assert (row.model_name, row.metrics) == (
        "Claude Haiku 4.5 (Thinking 16K)",
        {"Accuracy": 40.0},
    )
    assert session.query(PaperTask).filter_by(paper_id=3, task_id=21).count() == 1
    signal = session.query(ModelReleaseSignal).one()
    assert (signal.lab, signal.model_name) == ("NVIDIA", "Nemotron 3.5 Super VL")

    second = _sync(session, snapshots)["v1"]
    assert (second.created, second.changed, second.deleted) == (0, 0, [])
    assert session.query(ModelReleaseSignal).one().sightings == 2


def test_boards_are_registered_for_all_three_versions():
    sync = BOARD_SYNCS["sync_arc_prize"]
    assert [board.dataset_slug for board in sync.boards] == [
        config.dataset_slug for config in VERSION_CONFIGS.values()
    ]
    assert all(
        board.row_per_paper and board.yield_to_unmanaged for board in BOARDS.values()
    )


def test_the_review_floor_counts_releases_not_configurations():
    session = _session()
    snapshot = _snapshot(
        "v3",
        [
            _entry(
                "v3",
                f"fable-{effort}",
                "anthropic-claude-fable-5",
                f"Fable {effort}",
                10,
            )
            for effort in ("low", "medium", "high")
        ],
    )
    board, entries = leaderboard_board(snapshot)

    with pytest.raises(RuntimeError, match="only 1 reviewed models"):
        LiveLeaderboardSyncService(session, replace(board, min_selected=3)).sync(
            entries
        )
