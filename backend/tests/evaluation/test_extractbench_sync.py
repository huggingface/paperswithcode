"""Validation and idempotency tests for the ExtractBench live sync."""

from dataclasses import replace

import httpx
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
from backend.services.leaderboard_sync.boards import BOARD_SYNCS
from backend.services.leaderboard_sync.extractbench import (
    BOARD,
    EXCLUDED_PROVIDERS,
    EXTRACTBENCH_CSV_URL,
    EXTRACTBENCH_SOURCE_URL,
    GROUNDING_METRICS,
    MODEL_PAPER_IDENTITIES,
    PRIMARY_METRIC_NAME,
    fetch_extractbench_leaderboard,
    leaderboard_entries,
    parse_extractbench_leaderboard,
)
from backend.services.leaderboard_sync.catalog import ModelIdentity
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


HEADER = (
    "Provider,Category,Overall,Short,Medium,Long,Cost_Per_Page,"
    "Word_Grounding,Page_Grounding\n"
)


def _row(
    provider: str,
    overall: float,
    *,
    word: float | None = None,
    page: float | None = None,
    cost: str = "",
    category: str = "OSS",
) -> str:
    word = overall - 10 if word is None else word
    page = overall - 5 if page is None else page
    return (
        f"{provider},{category},{overall},{overall},{overall},{overall},{cost},"
        f"{word},{page}\n"
    )


def _csv(count: int = 30) -> str:
    return HEADER + "".join(
        _row(f"model-{index}", 50 + index / 10) for index in range(count)
    )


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
    task = Task(id=308, name="Document Understanding", slug="document-understanding")
    dataset = Dataset(id=900, name="ExtractBench", slug="extractbench")
    metrics = [
        Metric(id=100 + index, name=name, direction="higher_is_better")
        for index, name in enumerate(BOARD.metrics)
    ]
    session.add_all([task, dataset, *metrics])
    session.add(TaskDataset(task_id=task.id, dataset_id=dataset.id))
    session.add_all(
        TaskDatasetMetric(task_id=task.id, dataset_id=dataset.id, metric_id=metric.id)
        for metric in metrics
    )
    session.add_all(
        Paper(
            id=1000 + index,
            title=f"Model {index}",
            source="external",
            source_url=f"https://example.com/model-{index}",
            version="v1",
            is_latest_version=True,
        )
        for index in range(30)
    )
    session.commit()
    return session


def test_parse_and_fetch_leaderboard_csv():
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == EXTRACTBENCH_CSV_URL
        return httpx.Response(200, text=_csv())

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        entries = fetch_extractbench_leaderboard(client)

    assert len(entries) == 30
    assert entries[0].provider == "model-0"
    assert entries[0].value_f1 == 50
    assert entries[0].grounding == {"Word Grounding F1": 40, "Page Grounding F1": 45}
    assert entries[0].cost_per_page_usd is None
    assert set(entries[0].metrics) == set(BOARD.metrics)


def test_parser_omits_grounding_only_for_systems_without_evidence():
    entries = parse_extractbench_leaderboard(
        _csv(29) + _row("no-evidence", 80, word=0, page=0)
    )
    assert entries[-1].metrics == {PRIMARY_METRIC_NAME: 80}

    entries = parse_extractbench_leaderboard(
        _csv(29) + _row("page-only", 80, word=0, page=60)
    )
    assert entries[-1].grounding == {"Word Grounding F1": 0, "Page Grounding F1": 60}


def test_parser_keeps_the_best_overall_row_per_provider():
    entries = parse_extractbench_leaderboard(
        _csv()
        + _row("Muse Code (Ember 1.1)", 94.11, category="Coding Agents")
        + _row("Muse Code (Ember 1.1)", 94.25, category="Coding Agents")
        + _row("Muse Code (Ember 1.1)", 94.23, category="Coding Agents")
        + _row("model-0", 10)
    )
    by_provider = {entry.provider: entry for entry in entries}
    assert len(entries) == 31
    assert by_provider["Muse Code (Ember 1.1)"].value_f1 == 94.25
    assert by_provider["model-0"].value_f1 == 50


def test_parser_rejects_malformed_upstream_data():
    with pytest.raises(ValueError, match="expected 30-400"):
        parse_extractbench_leaderboard(_csv(29))
    with pytest.raises(ValueError, match="missing columns"):
        parse_extractbench_leaderboard("Provider,Overall\nA,1\n")
    with pytest.raises(ValueError, match="outside 0-100"):
        parse_extractbench_leaderboard(_csv() + _row("too-high", 101))
    with pytest.raises(ValueError, match="Word Grounding F1 is invalid"):
        parse_extractbench_leaderboard(_csv() + "blank,OSS,50,50,50,50,,,50\n")
    with pytest.raises(ValueError, match="cost is negative"):
        parse_extractbench_leaderboard(_csv() + _row("bad-cost", 10, cost="-1"))


@pytest.mark.parametrize(
    ("provider", "key"),
    [
        (
            "Codex (GPT-6.1 Sol Evidence)",
            "https://openai.com/index/introducing-gpt-6-1-sol/",
        ),
        (
            "Codex (GPT-6.1 Terra Evidence)",
            "https://openai.com/index/introducing-gpt-6-1-terra",
        ),
    ],
)
def test_codex_rows_resolve_to_the_gpt_6_1_releases(provider, key):
    assert MODEL_PAPER_IDENTITIES[provider].key == key


def test_third_party_harness_is_a_reviewed_exclusion():
    assert "KYNEX (GPT-5.4)" in EXCLUDED_PROVIDERS
    assert "KYNEX (GPT-5.4)" not in MODEL_PAPER_IDENTITIES


LEGACY_PREFIX = managed_methodology_prefix("ExtractBench")


def _board(count: int = 30, excluded: frozenset[str] = frozenset()):
    return replace(
        BOARD,
        identities={
            f"model-{index}": ModelIdentity(
                f"model-{index}",
                source_url=f"https://example.com/model-{index}",
                is_open=True,
            )
            for index in range(count)
            if f"model-{index}" not in excluded
        },
        excluded={label: "not a model" for label in excluded},
    )


def _sync(session, board, entries, *, commit: bool = True):
    return LiveLeaderboardSyncService(session, board).sync(
        leaderboard_entries(entries, board), commit=commit
    )


def _legacy(model_name: str, provider: str, value: float) -> Evaluation:
    return Evaluation(
        paper_id=1000,
        task_id=308,
        dataset_id=900,
        model_name=model_name,
        methodology=f"{LEGACY_PREFIX} provider={provider}; old.",
        metrics={PRIMARY_METRIC_NAME: value, "Word Grounding F1": 1.0},
        best_metric=PRIMARY_METRIC_NAME,
        source_url=EXTRACTBENCH_SOURCE_URL,
    )


def test_reviewed_identities_are_well_formed_and_registered():
    assert not set(MODEL_PAPER_IDENTITIES) & EXCLUDED_PROVIDERS
    assert all(identity.key for identity in MODEL_PAPER_IDENTITIES.values())
    assert BOARD_SYNCS["sync_extractbench"].board is BOARD
    assert BOARD.extra_metrics == tuple(name for name, _ in GROUNDING_METRICS)
    assert len(BOARD.identities) >= BOARD.min_selected


def test_engine_revises_legacy_rows_and_never_adopts_hand_rows():
    session = _session()
    board = _board(excluded=frozenset({"model-29"}))
    legacy = _legacy("Old label", "model-0", 10)
    session.add_all(
        [
            legacy,
            _legacy("Gone model", "gone", 5),
            Evaluation(
                paper_id=1001,
                task_id=308,
                dataset_id=900,
                model_name="Model One (paper table)",
                methodology="Human curated",
                metrics={PRIMARY_METRIC_NAME: 99},
                best_metric=PRIMARY_METRIC_NAME,
            ),
        ]
    )
    session.commit()
    legacy_id = legacy.id
    entries = parse_extractbench_leaderboard(
        HEADER
        + "".join(_row(f"model-{index}", 50 + index / 10) for index in range(1, 30))
        + _row("Brand New Product", 95, category="Specialized APIs")
        + _row("model-0", 70, word=0, page=0, cost="0.075")
    )

    first = _sync(session, board, entries)

    assert (first.matched, first.renamed, first.excluded) == (29, 1, 1)
    assert first.deleted == ["Gone model"]
    assert first.unreviewed == []
    rows = {row.model_name: row for row in session.query(Evaluation).all()}
    updated = rows["model-0"]
    assert updated.id == legacy_id
    assert updated.metrics == {PRIMARY_METRIC_NAME: 70}
    assert "$0.075/page" in updated.methodology
    assert "no grounding evidence returned" in updated.methodology
    assert rows["Model One (paper table)"].methodology == "Human curated"
    assert rows["model-1"].metrics["Word Grounding F1"] == pytest.approx(40.1)
    assert session.query(PaperTask).count() == 29

    second = _sync(session, board, entries)
    assert (second.created, second.changed, second.deleted) == (0, 0, [])


def test_unknown_models_match_announcements_or_become_radar_signals():
    session = _session()
    session.add(
        Paper(
            id=2000,
            title="Introducing Nova Parse 2",
            source="external",
            source_url="https://example.com/nova-parse-2",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 2000)
    session.commit()
    entries = parse_extractbench_leaderboard(
        _csv()
        + _row("Nova Parse 2", 91, category="Commercial VLM")
        + _row("OpenAI GPT-9 Mini", 88, category="Commercial VLM")
        + _row("Acme Extract", 93, category="Specialized APIs")
    )

    first = _sync(session, _board(), entries)
    second = _sync(session, _board(), entries)

    assert first.auto_matched == second.auto_matched == ["Nova Parse 2"]
    assert first.unreviewed == ["OpenAI GPT-9 Mini"]
    assert (first.created, second.created) == (31, 0)
    row = session.query(Evaluation).filter(Evaluation.paper_id == 2000).one()
    assert (row.model_name, row.metrics[PRIMARY_METRIC_NAME]) == ("Nova Parse 2", 91)
    assert row.is_open is False
    signal = session.query(ModelReleaseSignal).one()
    assert (signal.lab, signal.model_name, signal.sightings) == (
        "OpenAI",
        "GPT-9 Mini",
        2,
    )


def test_auto_matched_oss_rows_are_open():
    session = _session()
    session.add(
        Paper(
            id=2000,
            title="Nova Parse 2: Open Document Extraction",
            source="external",
            source_url="https://example.com/nova-parse-2",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 2000)
    session.commit()

    _sync(
        session,
        _board(),
        parse_extractbench_leaderboard(_csv() + _row("Nova Parse 2", 91)),
    )

    row = session.query(Evaluation).filter(Evaluation.paper_id == 2000).one()
    assert row.is_open is True


def test_collapse_unlinked_metrics_and_missing_papers():
    session = _session()
    entries = parse_extractbench_leaderboard(_csv())
    with pytest.raises(RuntimeError, match="only 10 reviewed models"):
        _sync(session, _board(10), entries)

    board = _board()
    identities = dict(board.identities)
    identities["model-29"] = ModelIdentity(
        "model-29", source_url="https://example.com/unindexed"
    )
    stats = _sync(session, replace(board, identities=identities), entries, commit=False)
    assert (stats.missing_papers, stats.matched) == (["model-29"], 29)
    assert session.query(Evaluation).count() == 0

    session.query(TaskDatasetMetric).delete()
    session.commit()
    with pytest.raises(RuntimeError, match="not linked to the task"):
        _sync(session, board, entries)
