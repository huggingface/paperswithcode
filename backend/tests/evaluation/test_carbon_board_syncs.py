"""Parsing and sync tests for the frontier boards added with Gemini 4 Carbon."""

import re
import json
from datetime import UTC, datetime
from decimal import Decimal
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
from backend.services.leaderboard_sync import boards
from backend.services.leaderboard_sync.board_identities import IDENTITIES
from backend.services.leaderboard_sync.model_matching import (
    family_lab,
    link_owner,
    vendor_label_model,
)
from backend.services.leaderboard_sync.engine import (
    LeaderboardEntry,
    LiveLeaderboard,
    LiveLeaderboardSyncService,
    ModelIdentity,
    js_literal,
)


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_element, _compiler, **_kw):
    return "INTEGER"


@compiles(ARRAY, "sqlite")
@compiles(JSONB, "sqlite")
@compiles(TSVECTOR, "sqlite")
def _compile_postgres_types_sqlite(_element, _compiler, **_kw):
    return "JSON"


FIXTURES = Path(__file__).parent / "fixtures" / "carbon_boards"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text()


def _by_name(entries: list[LeaderboardEntry]) -> dict[str, LeaderboardEntry]:
    return {entry.name: entry for entry in entries}


def test_js_literal_decodes_minified_and_hand_written_data():
    source = "x=1,m={vb2:{'A b':{v:.5,w:-.25,list:[1,2,],}}, /* note */ n:'it\\'s'};"
    assert js_literal(source, source.index("{"), "m") == {
        "vb2": {"A b": {"v": 0.5, "w": -0.25, "list": [1, 2]}},
        "n": "it's",
    }
    with pytest.raises(ValueError, match="not plain data"):
        js_literal("m={a:f(1)}", 2, "m")
    with pytest.raises(ValueError, match="unterminated"):
        js_literal("m={a:[1}", 2, "m")


def test_parse_vals_index_picks_the_ranked_table():
    entries = boards.parse_vals_index(_fixture("vals_index.html"))
    assert len(entries) == 29
    carbon = _by_name(entries)["Gemini 4 Carbon"]
    assert (carbon.value, carbon.harness) == (70.36, None)
    assert carbon.detail == "70.36% Accuracy"


def test_parse_swe_sweep_converts_fractions_to_percent():
    entries = _by_name(boards.parse_swe_sweep(_fixture("swe_sweep.html")))
    assert len(entries) == 13
    assert entries["Opus 5.5 (xhigh)"].value == 3.61
    assert entries["Opus 5.5 (xhigh)"].harness == "mini-SWE-agent"
    assert entries["Opus 5.5 (xhigh)"].lab == "Anthropic"


def test_parse_vending_bench_2_reads_every_model_from_the_chunk():
    entries = _by_name(
        boards.parse_vending_bench_2(_fixture("vending_bench_2_chunk.js"))
    )
    assert len(entries) == 73
    carbon = entries["Gemini 4 Carbon"]
    assert carbon.value == 16484.21
    assert carbon.detail.startswith("$16,484.21 mean final balance over ")


def test_fetch_vending_bench_2_follows_imports_to_the_data_chunk():
    chunk = _fixture("vending_bench_2_chunk.js")
    pages = {
        boards.VENDING_BENCH_2_URL: '<link href="../_app/immutable/nodes/27.abc.js">'
        '<link href="../_app/immutable/chunks/unrelated.js">',
        "https://andonlabs.com/_app/immutable/nodes/27.abc.js": 'import{a}from"../chunks/data.js";',
        "https://andonlabs.com/_app/immutable/chunks/data.js": chunk,
    }

    def handler(request):
        return httpx.Response(200, text=pages[str(request.url)])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert len(boards.fetch_vending_bench_2(client)) == 73


def test_parse_vending_bench_2_reads_the_json_parse_chunk():
    chunk = _fixture("vending_bench_2_chunk_2026-11-06.js")
    assert 'runs:JSON.parse(`{"vb2":{' in chunk
    entries = _by_name(boards.parse_vending_bench_2(chunk))
    assert len(entries) == 73
    assert entries["Claude Fable 5 - High"].value == 5680.26
    assert entries["Claude Fable 5 - High"].detail == (
        "$5,680.26 mean final balance over 5 runs"
    )


def test_fetch_vending_bench_2_resolves_the_route_node_through_the_app_entry():
    pages = {
        boards.VENDING_BENCH_2_URL: (
            '<link href="../_app/immutable/entry/app.xyz.js">'
            '<link href="../_app/immutable/nodes/0.abc.js">'
            "<script>kit.start(app, element, {node_ids: [0, 3, 26], data: []});"
            "</script>"
        ),
        "https://andonlabs.com/_app/immutable/entry/app.xyz.js": (
            '["../nodes/2.aaa.js","../nodes/26.CKje-A28.js"],'
            "()=>import(`../nodes/26.CKje-A28.js`),()=>import(`../nodes/3.q.js`)"
        ),
        "https://andonlabs.com/_app/immutable/nodes/0.abc.js": "export{};",
        "https://andonlabs.com/_app/immutable/nodes/3.q.js": "export{};",
        "https://andonlabs.com/_app/immutable/nodes/26.CKje-A28.js": (
            'import{t as z}from"../chunks/3yXS6ZzI.js";let e=z.runs.vb2;'
        ),
        "https://andonlabs.com/_app/immutable/chunks/3yXS6ZzI.js": _fixture(
            "vending_bench_2_chunk_2026-11-06.js"
        ),
    }

    def handler(request):
        return httpx.Response(200, text=pages[str(request.url)])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert len(boards.fetch_vending_bench_2(client)) == 73


def test_parse_blueprint_bench_2_skips_human_and_floor_rows():
    entries = _by_name(
        boards.parse_blueprint_bench_2(_fixture("blueprint_bench_2.html"))
    )
    assert entries["Gemini 4 Carbon"].value == 0.586
    assert not any(name.endswith("*") for name in entries)
    assert all(entry.value > 0 for entry in entries.values())


def test_parse_riemann_bench_reads_visible_percentages():
    entries = _by_name(boards.parse_riemann_bench(_fixture("riemann_bench.html")))
    assert len(entries) == 21
    assert entries["GPT 5.6 Sol"].value == pytest.approx(83.2)
    assert "Hy4 Preview" in entries
    board = boards.BOARD_SYNCS["sync_riemann_bench"].board
    assert "v1.1 answer keys" in board.protocol
    reviewed = [name for name in entries if name in board.identities]
    assert len(reviewed) == 21 >= board.min_selected


def test_parse_cwe_bench_reads_the_v2_json_ld_item_list():
    entries = _by_name(boards.parse_cwe_bench(_fixture("cwe_bench.html")))
    assert len(entries) == 11
    opus = entries["Claude Opus 5.5"]
    assert (opus.value, opus.harness) == (67.1, "Claude Code")
    assert opus.detail == "pass@1 67.1% over all 250 tasks (pass@4 79.2%)"
    board = boards.BOARD_SYNCS["sync_cwe_bench"].board
    assert board.dataset_slug == "cwe-bench-v2"
    assert set(entries) == set(board.identities)


def test_parse_exploitgym_keeps_only_six_hour_full_set_runs():
    entries = _by_name(boards.parse_exploitgym(_fixture("exploitgym.json")))
    assert entries["GPT-5.6 Sol"].value == 33.7
    assert entries["GPT-5.6 Sol"].harness == "Codex CLI"
    assert entries["Claude Opus 5.5"].harness == "Not reported"
    assert "GPT-5.4" not in entries
    assert "GPT-6 Astra" not in entries
    assert all("subset" not in entry.detail for entry in entries.values())


def test_parse_cybergym_keeps_the_default_model_focused_level_1_view():
    entries = boards.parse_cybergym(
        _fixture("cybergym.json"), now=datetime(2026, 10, 29, tzinfo=UTC)
    )
    by_label = {entry.label: entry for entry in entries}
    assert by_label["DeepSeek-V4-Pro (DeepSeek Agent)"].value == 83.3
    assert by_label["GPT-5.4 (OpenAI Agent)"].value == 79.0
    assert by_label["GPT-5.4 (Codex CLI)"].value == 66.3
    names = {entry.name for entry in entries}
    assert "Multi-model (DeepSeek-V4.1-Flash, Abliterated GLM-5.2)" not in names
    assert all("dynamic" not in entry.detail for entry in entries)
    assert len(entries) == 44


def test_parse_critpt_reads_the_original_no_harness_scores():
    entries = _by_name(boards.parse_critpt(_fixture("aa_critpt.html")))
    assert len(entries) == 27
    assert entries["GPT-6 Astra (max)"].value == 31.71
    assert entries["GPT-6 Astra (max)"].lab == "OpenAI"
    assert entries["GPT-6 Astra (max)"].harness is None
    assert "Gemini 4 Carbon (high)" not in entries


def test_parse_critpt_v2_reads_the_agentic_score_not_the_hard_one():
    entries = _by_name(boards.parse_critpt_v2(_fixture("aa_critpt_v2.html")))
    assert len(entries) == 28
    assert entries["GPT-6 Astra (max)"].value == 83.14
    assert entries["Gemini 4 Carbon (high)"].value == 82.29
    assert "gemini-4-carbon" in entries["Gemini 4 Carbon (high)"].detail
    source = _fixture("aa_critpt_v2.html")
    with pytest.raises(ValueError, match="has 2 model lists for 'critpt-v2'"):
        boards.parse_critpt_v2(source.replace('\\"slug\\":\\"critpt-v2-hard\\",', ""))


def test_parse_critpt_fails_when_the_page_layout_changes():
    source = _fixture("aa_critpt.html")
    with pytest.raises(ValueError, match="no Next.js data chunks"):
        boards.parse_critpt(source.replace("self.__next_f.push", "self.__x.push"))
    with pytest.raises(ValueError, match="has 0 model lists for 'critpt'"):
        boards.parse_critpt(source.replace('\\"critpt\\"', '\\"critPt\\"'))
    with pytest.raises(ValueError, match="has 0 entries"):
        boards.parse_critpt(source.replace('\\"score\\"', '\\"critpt\\"'))


def test_parse_terminal_bench_science_tags_aa_runs_with_mini_swe_agent():
    entries = _by_name(
        boards.parse_terminal_bench_science(_fixture("aa_terminal_bench_science.html"))
    )
    assert len(entries) == 28
    assert entries["Gemini 4 Carbon (high)"].value == 64.76
    assert entries["Gemini 4 Carbon (high)"].harness == "mini-SWE-agent"
    assert entries["Inkling (xhigh)"].value == 0
    board = boards.BOARD_SYNCS["sync_terminal_bench_science"].board
    assert not board.adopt_unmanaged


def test_critpt_keeps_self_reported_rows_and_reviews_aa_names():
    board = boards.BOARD_SYNCS["sync_critpt"].board
    for name in ("K2 Horizon 375B A23B", "Nemotron 3.5 Super VL", "Beam 1.0"):
        assert board.excluded[name]
        assert name not in board.identities
    assert board.identities["Inkling (xhigh)"].model_name == "Inkling"
    assert board.identities["GPT-5.6 Sol (max)"].model_name == "GPT-5.6 Sol (max)"
    v2 = boards.BOARD_SYNCS["sync_critpt_v2"].board
    assert v2.dataset_slug == "critpt-v2" and not v2.excluded
    assert "Beam 1.0" in v2.identities


def test_aa_science_boards_review_the_models_charted_on_2027_01_01():
    charted = {
        "Claude Opus 5.6 (max)",
        "Claude Sonnet 5.6 (max)",
        "Claude Fable 5.2 (max)",
        "GPT-6.3 Astra (max)",
        "GPT-6.2 Sol (max)",
        "Gemini 4 Neon (xhigh)",
        "Gemini Helium (xhigh)",
        "MiniMax-M4 (max)",
        "GLM-5.4 (max)",
        "Muse Ember 1.1 (max)",
    }
    for job in ("sync_critpt_v2", "sync_terminal_bench_science"):
        identities = boards.BOARD_SYNCS[job].board.identities
        assert charted <= set(identities)
        assert identities["Muse Ember 1.1 (max)"].source_url == (
            "https://research.meta.ai/blog/muse-ember-1-1"
        )


def test_beam_resolves_to_its_arxiv_paper_on_every_board():
    slugs = [slug for slug, ids in boards.IDENTITIES.items() if "Beam 1.0" in ids]
    assert set(slugs) == {
        "vals-index-v2-2",
        "riemann-bench",
        "critpt-v2",
        "terminal-bench-science-0-1",
    }
    for slug in slugs:
        beam = boards.IDENTITIES[slug]["Beam 1.0"]
        assert beam.arxiv_id == "2611.26358"
        assert beam.source_url is None


def test_parse_cybergym_waits_for_held_back_rows():
    data = json.loads(_fixture("cybergym.json"))
    row = next(r for r in data["level1"] if r["model"] == "GLM-5.1")
    row["visible_after"] = "2026-11-01T00:00:00-07:00"
    entries = boards.parse_cybergym(
        json.dumps(data), now=datetime(2026, 10, 29, tzinfo=UTC)
    )
    assert "GLM-5.1" not in {entry.name for entry in entries}


def test_parse_patcheval_verified_reads_the_readme_results_table():
    entries = _by_name(
        boards.parse_patcheval_verified(_fixture("patcheval_verified.md"))
    )
    assert entries["gpt-5.6-sol"].value == 83.91
    assert entries["gpt-5.6-sol"].harness == "Codex"
    assert entries["seed-2.1-turbo"].harness == "Trae CLI"
    assert entries["GLM 5.2"].harness == "OpenCode"
    assert "193/230 CVEs repaired" in entries["gpt-5.6-sol"].detail
    assert set(entries) == set(IDENTITIES["patcheval-verified"])


@pytest.mark.parametrize(
    ("parse", "fixture", "old", "new", "message"),
    [
        (
            boards.parse_vals_index,
            "vals_index.html",
            "Accuracy",
            "Score",
            "0 ranked tables",
        ),
        (
            boards.parse_blueprint_bench_2,
            "blueprint_bench_2.html",
            ">Score<",
            ">Points<",
            "header changed",
        ),
        (
            boards.parse_cwe_bench,
            "cwe_bench.html",
            "pass@1 67.1%, pass@4 79.2% over 250 tasks",
            "pass@1 67.1%, pass@4 79.2% over 100 tasks",
            "description changed",
        ),
        (
            boards.parse_riemann_bench,
            "riemann_bench.html",
            "Riemann-bench Leaderboard",
            "Leaderboard",
            "0 leaderboard blocks",
        ),
        (
            boards.parse_exploitgym,
            "exploitgym.json",
            '"total": 869',
            '"total": 9',
            "instance total changed",
        ),
        (
            boards.parse_cybergym,
            "cybergym.json",
            '"level1"',
            '"levelOne"',
            "no level1 list",
        ),
        (
            boards.parse_patcheval_verified,
            "patcheval_verified.md",
            "| Agent | Model | Pass@1 |",
            "| Agent | Model | Resolved |",
            "header changed",
        ),
        (
            boards.parse_critpt_v2,
            "aa_critpt_v2.html",
            '\\"score\\":0.831428571428571',
            '\\"score\\":83.1428571428571',
            "outside 0-1",
        ),
        (
            boards.parse_patcheval_verified,
            "patcheval_verified.md",
            "193/230",
            "193/300",
            "case count changed",
        ),
    ],
)
def test_parsers_fail_on_layout_changes(parse, fixture, old, new, message):
    source = _fixture(fixture)
    assert old in source
    with pytest.raises(ValueError, match=message):
        parse(source.replace(old, new, 1))


def test_every_board_has_identities_and_a_configured_fetcher():
    assert set(boards.BOARD_SYNCS) == {
        "sync_vals_index",
        "sync_swe_sweep",
        "sync_vending_bench_2",
        "sync_blueprint_bench_2",
        "sync_riemann_bench",
        "sync_cwe_bench",
        "sync_exploitgym",
        "sync_cybergym",
        "sync_patcheval_verified",
        "sync_critpt",
        "sync_critpt_v2",
        "sync_terminal_bench_science",
        "sync_vals_finance_agent",
        "sync_surge_chartography",
        "sync_swe_marathon",
        "sync_jevbench",
        "sync_rsi_exam",
        "sync_frontier_rsi",
        "sync_rsi_infra",
        "sync_hfe",
        "sync_coarena",
        "sync_tabarena",
        "sync_tabular_benchmarks",
        "sync_3d_arena",
        "sync_deepswe",
        "sync_programbench",
        "sync_frontiercs_2",
        "sync_open_tts",
        "sync_frontiercode",
        "sync_parsebench",
        "sync_parsebench_2",
        "sync_extractbench",
        "sync_artificial_analysis",
        "sync_arc_prize",
        "sync_mmteb_overall",
        "sync_mmeb_v2",
        "sync_mmeb_v3",
        "sync_open_asr",
        "sync_physics_iq_verified",
        "sync_rsi_inference",
        "sync_sle",
    }
    for sync in boards.BOARD_SYNCS.values():
        for board in sync.boards:
            assert len(board.identities) >= board.min_selected
            if board.dataset_slug in IDENTITIES:
                assert board.identities is IDENTITIES[board.dataset_slug]


TASK_ID = 15
DATASET_ID = 9000
METRIC = "Resolved"
OPUS = "https://www.anthropic.com/claude-opus-5-5"
SOL = "https://openai.com/index/gpt-5-6"


def _board(**overrides) -> LiveLeaderboard:
    fields = dict(
        source="Test Board",
        provider="test-board",
        url="https://example.com/board",
        task_slug="coding-agents",
        dataset_slug="test-board",
        metric=METRIC,
        identities={
            "Opus 5.5 (xhigh)": ModelIdentity("Claude Opus 5.5", source_url=OPUS),
            "Sol 5.6 (high)": ModelIdentity("GPT-5.6 Sol", source_url=SOL),
            "Sol 5.6 (xhigh)": ModelIdentity("GPT-5.6 Sol", source_url=SOL),
        },
        min_selected=2,
        protocol="Test protocol.",
    )
    return LiveLeaderboard(**{**fields, **overrides})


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
    session.add(Task(id=TASK_ID, name="Coding Agents", slug="coding-agents"))
    session.add(Dataset(id=DATASET_ID, name="Test Board", slug="test-board"))
    session.add(Metric(id=1, name=METRIC, direction="higher_is_better"))
    session.add(
        TaskDataset(task_id=TASK_ID, dataset_id=DATASET_ID, supports_harness=True)
    )
    session.add(TaskDatasetMetric(task_id=TASK_ID, dataset_id=DATASET_ID, metric_id=1))
    for paper_id, url in ((1, OPUS), (2, SOL)):
        session.add(
            Paper(
                id=paper_id,
                title=url,
                source="external",
                source_url=url,
                version="v1",
                is_latest_version=True,
            )
        )
    session.commit()
    return session


def _entry(name: str, value: float, harness: str | None = "mini-SWE-agent"):
    return LeaderboardEntry(name, value, f"{value}% resolved", harness=harness)


def _rows(session: Session) -> dict[str, Evaluation]:
    return {
        f"{row.model_name} ({row.harness})": row
        for row in session.query(Evaluation).filter(Evaluation.dataset_id == DATASET_ID)
    }


def test_sync_creates_rows_keeping_each_models_best_setting():
    session = _session()
    stats = LiveLeaderboardSyncService(session, _board()).sync(
        [
            _entry("Opus 5.5 (xhigh)", 3.61),
            _entry("Sol 5.6 (high)", 3.1),
            _entry("Sol 5.6 (xhigh)", 4.7),
        ]
    )
    rows = _rows(session)
    assert set(rows) == {
        "Claude Opus 5.5 (mini-SWE-agent)",
        "GPT-5.6 Sol (mini-SWE-agent)",
    }
    sol = rows["GPT-5.6 Sol (mini-SWE-agent)"]
    assert sol.metrics == {METRIC: 4.7}
    assert sol.methodology.startswith(
        "Managed by the Papers with Code Test Board live sync. "
        'Official leaderboard entry "Sol 5.6 (xhigh) (mini-SWE-agent)"'
    )
    assert sol.best_rank == 1 and sol.external is True
    assert sol.evaluated_on == datetime.now(UTC).date()
    assert (stats.created, stats.matched) == (2, 2)


def test_sync_adopts_a_hand_imported_row_and_its_unreported_harness():
    session = _session()
    hand = Evaluation(
        paper_id=1,
        task_id=TASK_ID,
        dataset_id=DATASET_ID,
        model_name="Claude Opus 5.5",
        harness="Not reported",
        metrics={METRIC: 3.6},
        best_metric=METRIC,
        methodology="Hand import from the system card.",
        is_open=False,
    )
    session.add(hand)
    session.commit()
    stats = LiveLeaderboardSyncService(session, _board()).sync(
        [_entry("Opus 5.5 (xhigh)", 3.61), _entry("Sol 5.6 (xhigh)", 4.7)]
    )
    assert stats.adopted == 1 and stats.created == 1
    assert (
        session.query(Evaluation).filter_by(model_name="Claude Opus 5.5").count() == 1
    )
    assert (hand.harness, hand.metrics) == ("mini-SWE-agent", {METRIC: 3.61})
    assert hand.source_url == "https://example.com/board"
    assert hand.methodology.endswith(
        "listed at https://example.com/board. Test protocol. "
        "Hand import from the system card."
    )

    again = LiveLeaderboardSyncService(session, _board()).sync(
        [_entry("Opus 5.5 (xhigh)", 3.61), _entry("Sol 5.6 (xhigh)", 4.7)]
    )
    assert (again.created, again.changed, again.adopted) == (0, 0, 0)


def test_sync_without_adoption_keeps_a_vendor_row_beside_the_rerun():
    session = _session()
    vendor = Evaluation(
        paper_id=1,
        task_id=TASK_ID,
        dataset_id=DATASET_ID,
        model_name="Claude Opus 5.5",
        harness="Claude Code",
        metrics={METRIC: 5.9},
        best_metric=METRIC,
        methodology="Hand import from the system card.",
        is_open=False,
    )
    session.add(vendor)
    session.commit()
    stats = LiveLeaderboardSyncService(session, _board(adopt_unmanaged=False)).sync(
        [_entry("Opus 5.5 (xhigh)", 3.61), _entry("Sol 5.6 (xhigh)", 4.7)]
    )
    assert (stats.adopted, stats.created) == (0, 2)
    assert (vendor.harness, vendor.metrics) == ("Claude Code", {METRIC: 5.9})
    assert (
        session.query(Evaluation).filter_by(model_name="Claude Opus 5.5").count() == 2
    )


def test_sync_skips_excluded_names_and_reports_rows_that_leave_upstream():
    session = _session()
    service = LiveLeaderboardSyncService(session, _board())
    service.sync([_entry("Opus 5.5 (xhigh)", 3.61), _entry("Sol 5.6 (xhigh)", 4.7)])

    board = _board(excluded={"Sol 5.6 (xhigh)": "partial run"})
    stats = LiveLeaderboardSyncService(session, board).sync(
        [
            _entry("Opus 5.5 (xhigh)", 3.7),
            _entry("Sol 5.6 (high)", 3.1),
            _entry("Sol 5.6 (xhigh)", 9.9),
        ]
    )
    assert stats.excluded == 1
    assert _rows(session)["GPT-5.6 Sol (mini-SWE-agent)"].metrics == {METRIC: 3.1}
    assert stats.missing_upstream == []

    gone = LiveLeaderboardSyncService(session, _board()).sync(
        [_entry("Opus 5.5 (xhigh)", 3.7), _entry("Sol 5.6 (high)", 3.1)]
    )
    assert gone.missing_upstream == []
    rows = _rows(session)
    assert len(rows) == 2


def test_sync_deletes_unannotated_rows_that_leave_upstream():
    session = _session()
    LiveLeaderboardSyncService(session, _board()).sync(
        [_entry("Opus 5.5 (xhigh)", 3.61), _entry("Sol 5.6 (xhigh)", 4.7)]
    )
    annotated = _rows(session)["Claude Opus 5.5 (mini-SWE-agent)"]
    annotated.methodology += " Reviewer checked the run logs."
    session.commit()

    stats = LiveLeaderboardSyncService(session, _board()).sync(
        [_entry("Sol 5.6 (high)", 3.1), _entry("Opus 5.5 (xhigh)", 3.7, "Codex")]
    )

    assert stats.deleted == []
    assert stats.missing_upstream == ["Claude Opus 5.5 (mini-SWE-agent)"]
    assert "Claude Opus 5.5 (mini-SWE-agent)" in _rows(session)

    gone = LiveLeaderboardSyncService(session, _board(min_selected=1)).sync(
        [_entry("Sol 5.6 (high)", 3.1)]
    )
    assert gone.deleted == ["Claude Opus 5.5 (Codex)"]
    assert gone.missing_upstream == ["Claude Opus 5.5 (mini-SWE-agent)"]
    assert set(_rows(session)) == {
        "Claude Opus 5.5 (mini-SWE-agent)",
        "GPT-5.6 Sol (mini-SWE-agent)",
    }


def test_boards_that_trim_old_models_report_instead_of_deleting():
    session = _session()
    LiveLeaderboardSyncService(session, _board()).sync(
        [_entry("Opus 5.5 (xhigh)", 3.61), _entry("Sol 5.6 (xhigh)", 4.7)]
    )
    stats = LiveLeaderboardSyncService(
        session, _board(min_selected=1, retire_missing=False)
    ).sync([_entry("Sol 5.6 (high)", 3.1)])
    assert stats.deleted == []
    assert stats.missing_upstream == ["Claude Opus 5.5 (mini-SWE-agent)"]
    assert "Claude Opus 5.5 (mini-SWE-agent)" in _rows(session)


def test_aa_boards_keep_models_they_stop_listing():
    assert {
        job
        for job, sync in boards.BOARD_SYNCS.items()
        for board in sync.boards
        if not board.retire_missing
    } == {
        "sync_critpt",
        "sync_critpt_v2",
        "sync_terminal_bench_science",
        "sync_artificial_analysis",
    }


def test_rows_carrying_another_boards_metric_only_lose_this_metric():
    session = _session()
    LiveLeaderboardSyncService(session, _board()).sync(
        [_entry("Opus 5.5 (xhigh)", 5.0), _entry("Sol 5.6 (xhigh)", 4.7)]
    )
    sol = _rows(session)["GPT-5.6 Sol (mini-SWE-agent)"]
    sol.metrics = {**sol.metrics, "Other": 1.0}
    session.commit()
    assert sol.best_rank == 2

    stats = LiveLeaderboardSyncService(session, _board()).sync(
        [_entry("Opus 5.5 (xhigh)", 5.0), _entry("Sol 5.6 (high)", 3.1, "Codex")]
    )

    assert stats.deleted == ["GPT-5.6 Sol (mini-SWE-agent)"]
    sol = _rows(session)["GPT-5.6 Sol (mini-SWE-agent)"]
    assert (sol.metrics, sol.best_metric, sol.best_rank) == (
        {"Other": 1.0},
        "Other",
        1,
    )


def test_sync_reports_unknown_models_to_the_release_radar():
    session = _session()
    stats = LiveLeaderboardSyncService(session, _board()).sync(
        [
            _entry("Opus 5.5 (xhigh)", 3.61),
            _entry("Sol 5.6 (xhigh)", 4.7),
            LeaderboardEntry(
                "Mystery 9", 1.0, "1.0% resolved", "mini-SWE-agent", "Lab X"
            ),
        ]
    )
    assert stats.unreviewed == ["Mystery 9 (mini-SWE-agent)"]
    assert session.query(ModelReleaseSignal).count() == 1


def _add_release(session: Session) -> ModelRelease:
    release = ModelRelease(
        id=7,
        paper_id=2,
        canonical_name="Mythos 7",
        publisher="Anthropic",
        aliases=[],
        is_open=False,
    )
    session.add(release)
    session.commit()
    return release


@pytest.mark.parametrize(
    ("effort_in_model_name", "model_name"),
    [(False, "Mythos 7"), (True, "Mythos 7 (max)")],
)
def test_auto_matched_effort_labels_keep_one_row_when_the_label_gains_an_alias(
    effort_in_model_name, model_name
):
    session = _session()
    release = _add_release(session)
    board = _board(effort_in_model_name=effort_in_model_name)
    entries = [
        _entry("Opus 5.5 (xhigh)", 3.61),
        _entry("Sol 5.6 (xhigh)", 4.7),
        _entry("Mythos 7 (max)", 6.0),
    ]
    first = LiveLeaderboardSyncService(session, board).sync(entries)
    assert first.auto_matched == ["Mythos 7 (max) (mini-SWE-agent)"]
    row = _rows(session)[f"{model_name} (mini-SWE-agent)"]

    session.add(
        ModelProviderAlias(
            model_release_id=release.id, provider="test-board", alias="Mythos 7 (max)"
        )
    )
    session.commit()
    again = LiveLeaderboardSyncService(session, board).sync(entries)
    assert (again.created, again.renamed) == (0, 0)
    assert _rows(session)[f"{model_name} (mini-SWE-agent)"] is row
    assert session.query(Evaluation).filter_by(paper_id=2).count() == 2


def test_sync_renames_the_managed_row_of_an_upstream_label():
    session = _session()
    _add_release(session)
    entries = [
        _entry("Opus 5.5 (xhigh)", 3.61),
        _entry("Sol 5.6 (xhigh)", 4.7),
        _entry("Mythos 7 (max)", 6.0),
    ]
    LiveLeaderboardSyncService(session, _board()).sync(entries)
    row = _rows(session)["Mythos 7 (mini-SWE-agent)"]
    row.model_name = "Mythos 7 (max)"
    row.methodology += " Reviewer note."
    session.commit()

    stats = LiveLeaderboardSyncService(session, _board()).sync(entries)
    assert (stats.created, stats.renamed) == (0, 1)
    assert row.model_name == "Mythos 7"
    assert row.methodology.endswith("Test protocol. Reviewer note.")
    assert stats.missing_upstream == []


def test_bare_model_names_reach_the_radar_with_their_family_lab():
    session = _session()
    LiveLeaderboardSyncService(session, _board()).sync(
        [
            _entry("Opus 5.5 (xhigh)", 3.61),
            _entry("Sol 5.6 (xhigh)", 4.7),
            LeaderboardEntry("Claude Mythos 6", 2.0, "2.0% resolved", "mini-SWE-agent"),
            LeaderboardEntry("Mystery 9", 1.0, "1.0% resolved", "mini-SWE-agent"),
        ]
    )
    signals = session.query(ModelReleaseSignal).all()
    assert [(s.lab, s.model_name) for s in signals] == [
        ("Anthropic", "Claude Mythos 6")
    ]


@pytest.mark.parametrize(
    ("name", "lab"),
    [
        ("GPT-6.2 Terra", "OpenAI"),
        ("o5-mini", "OpenAI"),
        ("Gemini 4.1 Pro", "Google DeepMind"),
        ("Qwen3.9-Max", "Alibaba"),
        ("Kimi K4", "Moonshot AI"),
        ("Nova 2", ""),
        ("Opus 5.5", "Anthropic"),
        ("Sol 5.6", ""),
    ],
)
def test_family_lab(name, lab):
    assert family_lab(name) == lab


def test_sync_refuses_a_collapsed_board_without_writing():
    session = _session()
    with pytest.raises(RuntimeError, match="only 1 reviewed models"):
        LiveLeaderboardSyncService(session, _board()).sync(
            [_entry("Opus 5.5 (xhigh)", 3.61)]
        )
    assert session.query(Evaluation).count() == 0


def test_sync_dry_run_rolls_back():
    session = _session()
    LiveLeaderboardSyncService(session, _board()).sync(
        [_entry("Opus 5.5 (xhigh)", 3.61), _entry("Sol 5.6 (xhigh)", 4.7)], commit=False
    )
    assert session.query(Evaluation).count() == 0


def test_parse_vals_index_ignores_empty_tables():
    html = _fixture("vals_index.html").replace("<body>", "<body><table></table>", 1)
    assert len(boards.parse_vals_index(html)) == 29


def test_riemann_fetch_sends_the_surge_browser_user_agent():
    seen = {}

    def handler(request):
        seen["agent"] = request.headers["User-Agent"]
        return httpx.Response(200, text=_fixture("riemann_bench.html"))

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert len(boards.BOARD_SYNCS["sync_riemann_bench"].fetch(client)) == 21
    assert seen["agent"].startswith("Mozilla/5.0 (X11; Linux x86_64)")


@pytest.mark.parametrize(
    ("name", "model_name"),
    [
        ("Feyospace-v1.1 (finetuned from Qwen3.8-27B)", "Feyospace-v1.1"),
        ("GPT-5.5-Cyber", "GPT-5.5-Cyber"),
        ("Claude Mythos Preview", "Claude Mythos Preview"),
        ("GLM-4.7", "GLM-4.7"),
        ("GPT-4.1", "GPT-4.1"),
    ],
)
def test_cybergym_reviews_released_models(name, model_name):
    board = boards.BOARD_SYNCS["sync_cybergym"].board
    assert board.identities[name].model_name == model_name
    assert name not in board.excluded


@pytest.mark.parametrize(
    "name",
    [
        "XekRung-1.5-27B-Preview (finetuned from Qwen3.8-27B)",
        "Basin (basin1-0912-pre-dpo)",
        "DeepSeek-V4-Pro Preview",
        "OpenHands-LM-32B",
    ],
)
def test_cybergym_excludes_preview_and_training_checkpoints(name):
    board = boards.BOARD_SYNCS["sync_cybergym"].board
    assert board.excluded[name]
    assert name not in board.identities


def test_vals_index_maps_the_open_mistral_large_4_release():
    identity = IDENTITIES["vals-index-v2-2"]["Mistral Large 4 OSS"]
    assert identity.is_open
    assert identity.source_url == (
        "https://huggingface.co/mistralai/Mistral-Large-4-1T-A52B/blob/main/"
        "assets/technical_report.pdf"
    )
    assert IDENTITIES["vals-index-v2-2"]["Mercury 3"].source_url == (
        "https://www.inceptionlabs.ai/blog/introducing-mercury-3"
    )


@pytest.mark.parametrize(
    ("label", "lab", "expected"),
    [
        ("OpenAI GPT-6.1 Sol (Reasoning Low)", "", ("GPT-6.1 Sol", "OpenAI")),
        (
            "Google Gemini 3.7 Flash (Thinking High)",
            "",
            ("Gemini 3.7 Flash", "Google DeepMind"),
        ),
        ("Qwen3.8 27B", "", ("Qwen3.8 27B", "Alibaba")),
        ("NovaOCR-3", "nova-lab", ("NovaOCR-3", "nova-lab")),
        ("Google Veo-Doc 2", "", ("Veo-Doc 2", "Google")),
    ],
)
def test_vendor_label_model(label, lab, expected):
    model = vendor_label_model(label, lab)
    assert (model.name, model.lab) == expected


def test_sync_keeps_reviewer_notes_and_other_metrics_of_managed_rows():
    session = _session()
    service = LiveLeaderboardSyncService(session, _board())
    entries = [_entry("Opus 5.5 (xhigh)", 3.61), _entry("Sol 5.6 (xhigh)", 4.7)]
    service.sync(entries)
    opus = _rows(session)["Claude Opus 5.5 (mini-SWE-agent)"]
    opus.methodology += " Reviewed against the paper."
    opus.metrics = {**opus.metrics, "Cost ($)": 12.0}
    session.commit()

    unchanged = service.sync(entries)
    assert unchanged.changed == 0
    revised = service.sync([_entry("Opus 5.5 (xhigh)", 3.9), entries[1]])
    assert revised.changed == 1
    assert opus.metrics == {METRIC: 3.9, "Cost ($)": 12.0}
    assert opus.methodology.endswith(
        "3.9% resolved, listed at https://example.com/board. Test protocol. "
        "Reviewed against the paper."
    )


def test_sync_appends_the_board_model_name_suffix():
    session = _session()
    LiveLeaderboardSyncService(session, _board(model_name_suffix=" (no tools)")).sync(
        [_entry("Opus 5.5 (xhigh)", 3.61), _entry("Sol 5.6 (xhigh)", 4.7)]
    )
    assert set(_rows(session)) == {
        "Claude Opus 5.5 (no tools) (mini-SWE-agent)",
        "GPT-5.6 Sol (no tools) (mini-SWE-agent)",
    }


@pytest.mark.parametrize(
    ("url", "owner"),
    [
        ("https://huggingface.co/nvidia/Kumo", "nvidia"),
        ("https://huggingface.co/blog/nvidia/kumo-tabular", "nvidia"),
        ("https://huggingface.co/spaces/nvidia/kumo-demo", "nvidia"),
        ("https://huggingface.co/datasets/nvidia/kumo-data", "nvidia"),
        ("https://huggingface.co/papers/2611.01234", ""),
        ("https://github.com/layer6ai-labs/TabDPT-inference/releases", "layer6ai-labs"),
        ("https://scikit-learn.org/stable/modules/neighbors.html", None),
    ],
)
def test_link_owner(url, owner):
    assert link_owner(url) == owner


def test_sync_keeps_an_unrounded_score_at_the_published_precision():
    session = _session()
    service = LiveLeaderboardSyncService(session, _board())
    sol = [_entry("Sol 5.6 (xhigh)", 4.7)]
    service.sync([_entry("Opus 5.5 (xhigh)", 3.61), *sol])
    opus = _rows(session)["Claude Opus 5.5 (mini-SWE-agent)"]
    opus.metrics = {METRIC: 3.614}
    session.commit()

    listed = LeaderboardEntry(
        "Opus 5.5 (xhigh)", Decimal("3.61"), "3.61% resolved", "mini-SWE-agent"
    )
    assert service.sync([listed, *sol]).changed == 0
    assert opus.metrics == {METRIC: 3.614}
    revised = LeaderboardEntry(
        "Opus 5.5 (xhigh)", Decimal("3.60"), "3.60% resolved", "mini-SWE-agent"
    )
    assert service.sync([revised, *sol]).changed == 1
    assert opus.metrics == {METRIC: 3.6}


def test_collapse_floor_counts_distinct_models_not_labels():
    session = _session()
    board = _board(min_selected=3)
    entries = [
        _entry("Opus 5.5 (xhigh)", 3.61),
        _entry("Sol 5.6 (high)", 3.1),
        _entry("Sol 5.6 (xhigh)", 4.7),
    ]
    with pytest.raises(RuntimeError, match="only 2 reviewed models"):
        LiveLeaderboardSyncService(session, board).sync(entries)


def test_every_shared_job_script_names_a_registered_sync():
    """A script on the shared job must name a BOARD_SYNCS job (one per lane
    for scripts that take a lane), or the job fails before fetching."""
    scripts = Path(__file__).parents[3] / ".github/workflows/scripts/hourly"
    for script in sorted(scripts.glob("*.py")):
        source = script.read_text()
        if "live_leaderboard_job import" not in source:
            continue
        call = re.search(r'main\(\s*"([a-z0-9_]+)"', source)
        assert call, script.name
        lanes = re.search(r"lanes=\(([^)]*)\)", source)
        names = (
            [f"{call[1]}_{lane}" for lane in re.findall(r'"([a-z0-9]+)"', lanes[1])]
            if lanes
            else [call[1]]
        )
        for name in names:
            assert name in boards.BOARD_SYNCS, (script.name, name)
