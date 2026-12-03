"""Parsing and sync tests for the FrontierCS 2 leaderboard."""

import re
from datetime import date
from pathlib import Path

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
from backend.services.leaderboard_sync import frontiercs_2 as service
from backend.services.leaderboard_sync import model_matching as matching
from backend.services.leaderboard_sync.frontiercs_2 import (
    BOARD,
    FCI,
    FRONTIERCS_2_DATA_URL,
    FRONTIERCS_2_URL,
    MODEL_IDENTITIES,
    PASS_RATE,
    FrontierCSLeaderboard,
    fetch_frontiercs_2,
    fetch_frontiercs_2_leaderboard,
    leaderboard_entries,
    parse_frontiercs_2,
)
from backend.services.leaderboard_sync.ownership import managed_methodology_prefix
from backend.services.leaderboard_sync.engine import (
    LiveLeaderboardSyncService,
    LiveSyncStats,
)
from backend.services import model_release_identity_service as identity
from backend.services.model_release_identity_service import title_announces_model
from backend.tests.evaluation.model_evidence import add_release_evidence


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_element, _compiler, **_kw):
    return "INTEGER"


@compiles(ARRAY, "sqlite")
@compiles(JSONB, "sqlite")
@compiles(TSVECTOR, "sqlite")
def _compile_postgres_types_sqlite(_element, _compiler, **_kw):
    return "JSON"


SOURCE_PATH = Path(__file__).parent / "fixtures" / "frontiercs_2_data.js"
SOURCE = SOURCE_PATH.read_text()
TASK_ID = 862
DATASET_ID = 3096


def _paper_keys() -> list[str]:
    return sorted({identity.paper_key for identity in MODEL_IDENTITIES.values()})


def _paper_id(key: str) -> int:
    return 1000 + _paper_keys().index(key)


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
    session.add(Task(id=TASK_ID, name="Auto-Research", slug="auto-research"))
    session.add(Dataset(id=DATASET_ID, name="FrontierCS 2", slug="frontiercs-2"))
    session.add(Metric(id=250, name=PASS_RATE, direction="higher_is_better"))
    session.add(Metric(id=251, name=FCI, direction="higher_is_better"))
    session.add(TaskDataset(task_id=TASK_ID, dataset_id=DATASET_ID))
    for metric_id in (250, 251):
        session.add(
            TaskDatasetMetric(
                task_id=TASK_ID, dataset_id=DATASET_ID, metric_id=metric_id
            )
        )
    for key in _paper_keys():
        arxiv = not key.startswith("https://")
        session.add(
            Paper(
                id=_paper_id(key),
                title=key,
                arxiv_id=key if arxiv else None,
                source="arxiv" if arxiv else "external",
                source_url=None if arxiv else key,
                version="v1",
                is_latest_version=True,
            )
        )
    session.commit()
    return session


def _sync(
    session: Session, leaderboard: FrontierCSLeaderboard, *, commit: bool = True
) -> LiveSyncStats:
    return LiveLeaderboardSyncService(session, BOARD).sync(
        leaderboard_entries(leaderboard), commit=commit
    )


def _rows(session: Session) -> dict[str, Evaluation]:
    return {
        f"{row.model_name} ({row.harness})": row
        for row in session.query(Evaluation)
        .filter(Evaluation.dataset_id == DATASET_ID)
        .all()
    }


def test_parse_and_fetch_the_leaderboard_constants():
    leaderboard = parse_frontiercs_2(SOURCE)
    assert leaderboard.updated == date(2026, 10, 27)
    assert len(leaderboard.entries) == 16
    by_label = {entry.label: entry for entry in leaderboard.entries}
    opus = by_label["Claude Opus 5.5 (Claude Code)"]
    assert (opus.pass_rate, opus.passes, opus.runs) == (58.3, 28, 48)
    assert (opus.fci, opus.fci_low, opus.fci_high) == (54, 45.3, 65.2)
    assert by_label["Gemini 4 Argon (Antigravity)"].upstream_id == "gemini-agy"
    assert by_label["Step 5 Preview (Step Code)"].fci_low == -4.3

    def handler(request):
        assert str(request.url) == FRONTIERCS_2_DATA_URL
        return httpx.Response(200, text=SOURCE)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert fetch_frontiercs_2_leaderboard(client) == leaderboard
    assert fetch_frontiercs_2(client) == leaderboard_entries(leaderboard)


def test_parser_reads_minified_fractions_without_a_leading_zero():
    current = (
        Path(__file__).parent / "fixtures" / "frontiercs_2_data_2026-11-06.js"
    ).read_text()
    assert "step:[12.1,.2,24.5,48]" in current
    leaderboard = parse_frontiercs_2(current)
    assert leaderboard.updated == date(2026, 11, 2)
    assert len(leaderboard.entries) == 18
    by_id = {entry.upstream_id: entry for entry in leaderboard.entries}
    assert (by_id["step"].fci, by_id["step"].fci_low) == (12.1, 0.2)
    assert by_id["minimax"].fci_low == -8.1
    assert by_id["carbon"].label == "Gemini 4 Carbon (Antigravity)"


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("PASS={", "PASSES={", "0 PASS literals"),
        ('UPDATED="', 'LAST="', "UPDATED date"),
        ("opus:[58.3,28,48]", "opus:[58.3,27,48]", "disagrees for opus"),
        ("opus:[58.3,28,48]", "opus:[58.3,28]", "missing for opus"),
        ("opus:[54,45.3,65.2,48]", "opus:[66,45.3,65.2,48]", "interval"),
        ('h:"Claude Code"', 'h:""', "malformed"),
        ("ECI={astra:", "ECI={astra:foo,x:", "not plain data"),
    ],
)
def test_parser_fails_loudly_on_layout_changes(old, new, message):
    assert old in SOURCE
    with pytest.raises(ValueError, match=message):
        parse_frontiercs_2(SOURCE.replace(old, new, 1))


@pytest.mark.parametrize("published", ["6.2", "6.3"])
def test_pass_rate_accepts_either_rounding_of_a_half_tenth(published):
    source = SOURCE.replace("step:[8.3,4,48]", f"step:[{published},1,16]", 1)
    entries = {e.upstream_id: e for e in parse_frontiercs_2(source).entries}
    assert entries["step"].pass_rate == float(published)


def test_parser_enforces_entry_bounds_and_uniqueness(monkeypatch):
    duplicated = SOURCE.replace('h:"Antigravity"', 'h:"Pi"', 1)
    with pytest.raises(ValueError, match="twice"):
        parse_frontiercs_2(duplicated)
    monkeypatch.setattr(service, "MIN_EXPECTED_ENTRIES", 20)
    with pytest.raises(ValueError, match="16 entries"):
        parse_frontiercs_2(SOURCE)


def test_first_run_creates_every_entry_and_second_run_is_a_no_op():
    session = _session()
    leaderboard = parse_frontiercs_2(SOURCE)
    stats = _sync(session, leaderboard)

    assert (stats.fetched, stats.matched, stats.created, stats.changed) == (
        16,
        16,
        16,
        0,
    )
    assert stats.unreviewed == stats.missing_papers == stats.deleted == []
    rows = _rows(session)
    assert len(rows) == 16
    opus = rows["Claude Opus 5.5 (Claude Code)"]
    assert opus.best_rank == 1 and opus.best_metric == PASS_RATE
    assert opus.metrics == {PASS_RATE: 58.3, FCI: 54}
    assert opus.evaluated_on == date(2026, 10, 27)
    assert opus.external and opus.external_source_url == FRONTIERCS_2_URL
    assert opus.methodology == (
        f"{managed_methodology_prefix('FrontierCS 2')} Official leaderboard entry "
        '"Claude Opus 5.5 (Claude Code)": 58.3% pass rate (28/48 runs beat the '
        "human reference), FCI 54.0 (90% interval 45.3 to 65.2), listed at "
        f"{FRONTIERCS_2_URL}. {BOARD.protocol}"
    )
    assert rows["Gemini 4 Argon (Antigravity)"].best_rank == 2
    assert rows["Gemini 4 Argon (Pi)"].metrics == {PASS_RATE: 39.6, FCI: 39}
    assert rows["DeepSeek-V4.1-Flash-1017 (DeepSeek Harness)"].is_open
    assert rows["GPT-6.1 Terra (Codex CLI)"].metrics == {PASS_RATE: 39.6, FCI: 44.8}
    kimi = rows["Kimi K3.1 Pro (Kimi Code)"]
    assert kimi.metrics == {PASS_RATE: 25.0, FCI: 35.1} and kimi.is_open
    assert {row.paper_id for row in session.query(PaperTask).all()} == {
        _paper_id(key) for key in _paper_keys()
    }

    again = _sync(session, parse_frontiercs_2(SOURCE))
    assert (again.matched, again.created, again.changed) == (16, 0, 0)
    assert len(_rows(session)) == 16


def test_score_updates_revise_the_row_and_unknown_models_are_reported():
    session = _session()
    _sync(session, parse_frontiercs_2(SOURCE))
    updated = (
        SOURCE.replace("opus:[58.3,28,48]", "opus:[60.4,29,48]", 1)
        .replace("opus:[54,45.3,65.2,48]", "opus:[55.1,46,66,48]", 1)
        .replace('name:"Step 5 Preview"', 'name:"Step 6"', 1)
    )
    stats = _sync(session, parse_frontiercs_2(updated))
    assert (stats.changed, stats.created) == (1, 0)
    assert stats.auto_matched == []
    assert stats.unreviewed == ["Step 6 (Step Code)"]
    assert stats.deleted == ["Step-5-Preview (Step Code)"]
    signal = session.query(ModelReleaseSignal).one()
    assert (signal.signal_key, signal.lab, signal.model_name) == (
        "stepfun/step6",
        "StepFun",
        "Step 6",
    )
    assert signal.lead_url == signal.source == FRONTIERCS_2_URL
    assert (signal.status, signal.sightings, signal.lead_is_official) == (
        "discovered",
        1,
        False,
    )
    _sync(session, parse_frontiercs_2(updated))
    assert session.query(ModelReleaseSignal).one().sightings == 2
    rows = _rows(session)
    assert rows["Claude Opus 5.5 (Claude Code)"].metrics == {
        PASS_RATE: 60.4,
        FCI: 55.1,
    }
    assert "Step-5-Preview (Step Code)" not in rows


def test_only_managed_rows_missing_upstream_are_deleted():
    session = _session()
    _sync(session, parse_frontiercs_2(SOURCE))
    opus = _rows(session)["Claude Opus 5.5 (Claude Code)"]
    session.add(
        Evaluation(
            paper_id=opus.paper_id,
            task_id=opus.task_id,
            dataset_id=DATASET_ID,
            model_name="Claude Opus 5.5",
            harness="Reviewer Harness",
            methodology="Added by hand from the paper.",
            metrics={PASS_RATE: 50.0},
        )
    )
    session.commit()
    later = (SOURCE_PATH.parent / "frontiercs_2_data_2026-11-06.js").read_text()
    stats = _sync(session, parse_frontiercs_2(later))
    rows = _rows(session)
    assert "Gemini 4 Argon (Pi)" in stats.deleted
    assert "Gemini 4 Argon (Pi)" not in rows
    assert "Gemini 4 Argon (Antigravity)" in rows
    assert "Claude Opus 5.5 (Reviewer Harness)" in rows
    assert sorted(row.best_rank for row in rows.values() if row.best_rank)[0] == 1


def test_dry_run_rolls_back_and_collapsed_selection_is_refused():
    session = _session()
    leaderboard = parse_frontiercs_2(SOURCE)
    _sync(session, leaderboard, commit=False)
    assert _rows(session) == {}
    with pytest.raises(RuntimeError, match="refusing"):
        _sync(
            session, FrontierCSLeaderboard(leaderboard.updated, leaderboard.entries[:5])
        )


def test_unconfigured_leaderboard_is_refused():
    session = _session()
    session.query(TaskDatasetMetric).filter(TaskDatasetMetric.metric_id == 251).delete()
    session.commit()
    with pytest.raises(RuntimeError, match="not linked"):
        _sync(session, parse_frontiercs_2(SOURCE))


def _new_model(source: str, upstream_id: str, name: str) -> str:
    """Rename one entry so it falls outside MODEL_IDENTITIES."""
    old = re.search(rf'{{id:"{upstream_id}",name:"[^"]+"', source).group(0)
    return source.replace(old, f'{{id:"{upstream_id}",name:"{name}"', 1)


def test_new_models_match_an_announcing_title_or_a_model_release():
    session = _session()
    session.add_all(
        [
            Paper(
                id=2001,
                title="Kimi K3.2: Open Agentic Intelligence",
                source="external",
                source_url="https://www.kimi.com/blog/kimi-k3-2",
                version="v1",
                is_latest_version=True,
            ),
            Paper(
                id=2002,
                title="Kimi K3.2 Pro: Advancing Open Intelligence",
                source="external",
                source_url="https://www.kimi.com/blog/kimi-k3-2-pro",
                version="v1",
                is_latest_version=True,
            ),
            Paper(
                id=2003,
                title="Introducing GPT-6.2",
                source="external",
                source_url="https://openai.com/index/introducing-gpt-6-2",
                version="v1",
                is_latest_version=True,
            ),
            ModelRelease(
                id=1,
                paper_id=2003,
                canonical_name="gpt-6.2-terra-2026-10",
                publisher="OpenAI",
                aliases=["GPT 6.2 Terra"],
                is_open=False,
            ),
            Paper(
                id=2004,
                title="Muse Spark 2",
                source="external",
                source_url="https://research.meta.ai/blog/muse-spark-2",
                version="v1",
                is_latest_version=True,
            ),
            ModelRelease(
                id=2,
                paper_id=2004,
                canonical_name="Muse Spark 2",
                publisher="Meta",
                aliases=[],
                is_open=True,
            ),
            HfArtifact(
                id=1,
                kind="model",
                repo_id="moonshotai/Kimi-K3.2",
                url="https://huggingface.co/moonshotai/Kimi-K3.2",
            ),
            PaperHfArtifact(paper_id=2001, hf_artifact_id=1),
        ]
    )
    add_release_evidence(session, 2001, 2002)
    session.commit()
    source = _new_model(SOURCE, "k3", "Kimi K3.2")
    source = _new_model(source, "terra", "GPT-6.2 Terra")
    source = _new_model(source, "muse", "Muse Spark 2")
    stats = _sync(session, parse_frontiercs_2(source))

    assert stats.auto_matched == [
        "GPT-6.2 Terra (Codex CLI)",
        "Muse Spark 2 (Muse Code)",
        "Kimi K3.2 (Kimi Code)",
    ]
    assert stats.unreviewed == stats.missing_papers == []
    assert session.query(ModelReleaseSignal).count() == 0
    rows = _rows(session)
    kimi = rows["Kimi K3.2 (Kimi Code)"]
    assert (kimi.paper_id, kimi.is_open) == (2001, True)
    assert kimi.hf_model_url == "https://huggingface.co/moonshotai/Kimi-K3.2"
    terra = rows["GPT-6.2 Terra (Codex CLI)"]
    assert (terra.paper_id, terra.is_open) == (2003, False)
    muse = rows["Muse Spark 2 (Muse Code)"]
    assert (muse.paper_id, muse.is_open) == (2004, True)
    assert muse.metrics == {PASS_RATE: 12.5, FCI: 22}
    assert 2001 in {row.paper_id for row in session.query(PaperTask).all()}
    assert {alias.alias for alias in session.query(ModelProviderAlias).all()} == {
        "GPT-6.2 Terra",
        "Muse Spark 2",
    }


def test_titles_without_evaluations_or_a_release_are_not_matched():
    session = _session()
    session.add(
        Paper(
            id=2001,
            title="Kimi K3.2: Open Agentic Intelligence",
            source="external",
            source_url="https://www.kimi.com/blog/kimi-k3-2",
            version="v1",
            is_latest_version=True,
        )
    )
    session.commit()
    source = parse_frontiercs_2(_new_model(SOURCE, "k3", "Kimi K3.2"))

    stats = _sync(session, source)

    assert stats.auto_matched == []
    assert stats.unreviewed == ["Kimi K3.2 (Kimi Code)"]
    assert session.query(ModelReleaseSignal).one().model_name == "Kimi K3.2"
    assert not session.query(Evaluation).filter_by(paper_id=2001).count()

    add_release_evidence(session, 2001)
    session.commit()
    assert _sync(session, source).auto_matched == ["Kimi K3.2 (Kimi Code)"]


def test_ambiguous_titles_are_not_matched(monkeypatch):
    session = _session()
    for paper_id, url in ((2001, "https://a.example/x"), (2002, "https://b.example/x")):
        session.add(
            Paper(
                id=paper_id,
                title="Kimi K3.2: Open Agentic Intelligence",
                source="external",
                source_url=url,
                version="v1",
                is_latest_version=True,
            )
        )
    add_release_evidence(session, 2001, 2002)
    session.commit()
    stats = _sync(session, parse_frontiercs_2(_new_model(SOURCE, "k3", "Kimi K3.2")))
    assert stats.auto_matched == []
    assert stats.unreviewed == ["Kimi K3.2 (Kimi Code)"]
    assert session.query(ModelReleaseSignal).one().model_name == "Kimi K3.2"

    session.get(Paper, 2002).is_latest_version = False
    session.add(
        Paper(
            id=2000,
            title="Kimi K3.2 Pro Technical Report",
            source="external",
            source_url="https://c.example/x",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 2000)
    session.commit()
    source = parse_frontiercs_2(_new_model(SOURCE, "k3", "Kimi K3.2"))
    assert _sync(session, source).auto_matched == ["Kimi K3.2 (Kimi Code)"]
    session.query(Evaluation).delete()
    session.commit()
    monkeypatch.setattr(identity, "TITLE_CANDIDATE_LIMIT", 1)
    assert _sync(session, source).auto_matched == []


@pytest.mark.parametrize(
    ("title", "name", "announces"),
    [
        ("Kimi K3.1 Pro: Advancing Open Intelligence", "Kimi K3.1 Pro", True),
        ("Introducing GPT-6.1 Terra", "GPT-6.1 Terra", True),
        ("GLM-5.3: From Vibe Coding to Agentic Engineering", "GLM 5.3", True),
        ("Kimi K3.1 Pro: Advancing Open Intelligence", "Kimi K3", False),
        ("Kimi K3.1 Pro: Advancing Open Intelligence", "Kimi K3.1", False),
        ("Evaluating GPT-6.1 Terra on Long Tasks", "GPT-6.1 Terra", False),
        ("GPT-6.1 Terra Is Not Robust", "GPT-6.1 Terra", False),
        ("Introducing GPT-6 Sol and Luna", "GPT-6 Sol", True),
        ("Introducing GPT-6 Sol and Luna", "GPT-6", False),
        ("Introducing GPT-6 Sol and Luna", "GPT-6 Luna", True),
        (
            "Introducing Claude Fable 5.2 and Claude Mythos 5.2",
            "Claude Fable 5.2",
            True,
        ),
        (
            "Introducing Claude Fable 5.2 and Claude Mythos 5.2",
            "Claude Mythos 5.2",
            True,
        ),
        (
            "Introducing Claude Fable 5.2 and Claude Mythos 5.2",
            "Claude Fable 5",
            False,
        ),
        ("Introducing Gemini 3.8 Flash and 3.8 Flash Cyber", "Gemini 3.8 Flash", True),
        (
            "Introducing Gemini 3.8 Flash and 3.8 Flash Cyber",
            "Gemini 3.8 Flash Cyber",
            True,
        ),
        ("Introducing Qwen4, Qwen4-VL & Qwen4-Coder", "Qwen4 Coder", True),
        ("Comparing GPT-6 Sol and Claude Opus 5.5", "Claude Opus 5.5", False),
        ("Claude Fable 5.2 and Claude Mythos 5.2", "Claude Mythos 5.2", False),
        ("Inkling-Small", "Inkling Small", True),
        ("Evaluating GPT-6 Sol and Luna on Long Tasks", "GPT-6 Luna", False),
        (", and", "GPT-6", False),
        ("Claude 3.7 Sonnet and Claude Code", "Claude 3.7 Sonnet", True),
        ("Claude 3.7 Sonnet and Claude Code", "Claude Code", False),
    ],
)
def test_title_announces_model(title, name, announces):
    assert title_announces_model(title, name) is announces


def test_effort_settings_match_their_base_model():
    session = _session()
    session.add(
        Paper(
            id=2101,
            title="Introducing GPT-6 Sol and Luna",
            source="external",
            source_url="https://openai.com/index/gpt-6-sol-and-luna",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 2101)
    session.commit()
    matcher = matching.LeaderboardModelMatcher(
        session,
        provider="test-board",
        leaderboard_name="Test",
        leaderboard_url="https://example.com/board",
    )

    matched = matcher.match(
        [
            matching.LeaderboardModel("GPT-6 Sol (max)", "OpenAI"),
            matching.LeaderboardModel("GPT-6 Sol (high)", "OpenAI"),
            matching.LeaderboardModel("GPT-6 Sol (Mini)", "OpenAI"),
        ]
    )

    assert {name: (m.paper_id, m.model_name) for name, m in matched.items()} == {
        "GPT-6 Sol (max)": (2101, "GPT-6 Sol"),
        "GPT-6 Sol (high)": (2101, "GPT-6 Sol"),
    }


def test_effort_settings_of_one_model_keep_its_best_row():
    session = _session()
    session.add(
        Paper(
            id=2102,
            title="Introducing Effort Model",
            source="external",
            source_url="https://lab.example/effort-model",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 2102)
    session.commit()
    source = _new_model(SOURCE, "astra", "Effort Model (max)")
    source = _new_model(source, "sol", "Effort Model (high)")
    parsed = parse_frontiercs_2(source)
    best = max(
        (e for e in parsed.entries if e.name.startswith("Effort Model")),
        key=lambda e: e.pass_rate,
    )

    _sync(session, parsed)

    effort_rows = [row for row in _rows(session).values() if row.paper_id == 2102]
    assert len(effort_rows) == 1
    assert effort_rows[0].model_name.startswith("Effort Model")
    assert effort_rows[0].metrics[PASS_RATE] == best.pass_rate


def test_engine_revises_pre_engine_rows_in_place():
    session = _session()
    prefix = managed_methodology_prefix("FrontierCS 2")
    opus_paper = _paper_id(MODEL_IDENTITIES["Claude Opus 5.5"].paper_key)

    def legacy(model_name: str, label: str, harness: str) -> Evaluation:
        return Evaluation(
            paper_id=opus_paper,
            task_id=TASK_ID,
            dataset_id=DATASET_ID,
            model_name=model_name,
            harness=harness,
            best_metric=PASS_RATE,
            metrics={PASS_RATE: 50.0, FCI: 40.0},
            methodology=(
                f'{prefix} Official leaderboard entry "{label}" ({harness}): '
                "50.0% pass rate (24/48 runs beat the human reference), FCI 40.0 "
                f"(90% interval 30.0 to 50.0), listed at {FRONTIERCS_2_URL}. "
                f"{BOARD.protocol}"
            ),
            source_url=FRONTIERCS_2_URL,
            external=True,
        )

    opus = legacy("Claude Opus 5.5", "Claude Opus 5.5", "Claude Code")
    gone = legacy("Claude Opus 5.4", "Claude Opus 5.4", "Claude Code")
    session.add_all([opus, gone])
    session.commit()
    opus_id = opus.id

    stats = _sync(session, parse_frontiercs_2(SOURCE))

    assert (stats.created, stats.deleted) == (15, ["Claude Opus 5.4 (Claude Code)"])
    row = _rows(session)["Claude Opus 5.5 (Claude Code)"]
    assert (row.id, row.metrics) == (opus_id, {PASS_RATE: 58.3, FCI: 54.0})
    assert row.methodology.startswith(
        f'{prefix} Official leaderboard entry "Claude Opus 5.5 (Claude Code)": '
    )
