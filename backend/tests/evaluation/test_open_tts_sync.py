"""Contract and idempotency tests for the living Open TTS sync."""

from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from backend.database.datasets_setup import add_open_tts_leaderboard as setup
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
from backend.services.leaderboard_sync import open_tts as tts
from backend.services.leaderboard_sync.boards import BOARD_SYNCS
from backend.services.leaderboard_sync.catalog import ModelIdentity, is_paper_backed
from backend.services.leaderboard_sync.engine import LiveLeaderboardSyncService
from backend.services.leaderboard_sync.open_tts import (
    DEFAULT_DATASETS,
    DEFAULT_LANGUAGE,
    SPACE_APP_URL,
    SPACE_SOURCE_URL,
    OpenTtsEntry,
    fetch_open_tts_leaderboard,
    parse_open_tts_leaderboard,
)
from backend.tests.evaluation.live_board_db import (
    DATASET_ID,
    board_session,
    legacy_row,
    rows_by_name,
)
from backend.tests.evaluation.model_evidence import add_release_evidence


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_element, _compiler, **_kw):
    return "INTEGER"


@compiles(ARRAY, "sqlite")
@compiles(JSONB, "sqlite")
@compiles(TSVECTOR, "sqlite")
def _compile_postgres_types_sqlite(_element, _compiler, **_kw):
    return "JSON"


def _payload(count: int = 15):
    return {
        "headers": [
            "Rank",
            "Model",
            "Average ER ⬇️",
            "Average RTFx ⬆️",
            "Size (B)",
            "License",
        ],
        "data": [
            [
                rank,
                (
                    '<a target="_blank" '
                    f'href="https://huggingface.co/org/model-{rank}">'
                    f"org/model-{rank} (variant)</a>"
                ),
                1 + rank / 10,
                rank * 2.5,
                0.5,
                "apache 2.0" if rank > 1 else "custom",
            ]
            for rank in range(1, count + 1)
        ],
    }


def _response(payload, *, language=None, datasets=None, clone=False):
    selected_language = language or [DEFAULT_LANGUAGE]
    selected_datasets = datasets or DEFAULT_DATASETS
    cloning = "with" if clone else "without"
    summary = (
        f"**{len(payload['data'])} model(s)** evaluated on **all** of "
        f"{', '.join(selected_language)} across **every** selected dataset — "
        f"averaged over {', '.join(selected_datasets)}, {cloning} voice cloning."
    )
    return (
        {"__type__": "update"},
        {"__type__": "update"},
        {"__type__": "update"},
        {"datatype": ["number"], "value": payload},
        *[{"__type__": "update"}] * 11,
        summary,
        "",
    )


def _view_api(languages=("🇬🇧 English", *tts.CORE_LANGUAGES, *tts.LANGUAGE_BOARDS)):
    def view_api(*, return_format, print_info):
        assert (return_format, print_info) == ("dict", False)
        langs = {
            "parameter_name": "langs",
            "type": {"items": {"enum": list(dict.fromkeys(languages))}},
        }
        return {"named_endpoints": {"/partial": {"parameters": [langs]}}}

    return staticmethod(view_api)


def test_parse_accepts_footnote_markers_after_model_link():
    payload = _payload()
    payload["data"][2][1] += "<sup>¹</sup>"
    payload["data"][3][1] += " <sup>2</sup>"

    entries = parse_open_tts_leaderboard(payload)

    assert len(entries) == 15
    assert entries[2].model_name == "org/model-3 (variant)"


def test_parse_accepts_new_badge_after_model_link():
    payload = _payload()
    badge = '<span style="display:inline-block;background:#10b981">NEW</span>'
    payload["data"][2][1] += badge + "<sup>²</sup>"
    payload["data"][3][1] += " " + badge

    entries = parse_open_tts_leaderboard(payload)

    assert len(entries) == 15
    assert entries[2].model_id == "org/model-3"
    assert entries[3].model_name == "org/model-4 (variant)"


def test_parse_and_fetch_default_public_leaderboard_contract():
    payload = _payload()

    class FakeClient:
        def __init__(self, url, *, verbose):
            assert url == SPACE_APP_URL
            assert verbose is False

        def predict(
            self, *, version, search, langs, datasets, clone, category, api_name
        ):
            assert version == "latest"
            assert search == ""
            assert langs == [DEFAULT_LANGUAGE]
            assert datasets == DEFAULT_DATASETS
            assert clone is False
            assert category == "all"
            assert api_name == "/partial"
            return _response(payload)

    entries = fetch_open_tts_leaderboard(FakeClient)

    assert entries[0] == OpenTtsEntry(
        model_id="org/model-1",
        model_name="org/model-1 (variant)",
        rank=1,
        wer=1.1,
        rtfx=2.5,
        is_open=True,
    )
    assert entries[1].model_id == "org/model-2"


def test_fetch_rejects_nondefault_or_missing_filter_summary():
    class WrongDatasetClient:
        def __init__(self, _url, *, verbose):
            assert verbose is False

        def predict(self, *_args, **_kwargs):
            return _response(_payload(), datasets=["Seed-TTS", "Gradium-hard"])

    with pytest.raises(ValueError, match="did not apply the requested default"):
        fetch_open_tts_leaderboard(WrongDatasetClient)

    class CloningClient:
        def __init__(self, _url, *, verbose):
            assert verbose is False

        def predict(self, *_args, **_kwargs):
            return _response(_payload(), clone=True)

    with pytest.raises(ValueError, match="did not apply the requested default"):
        fetch_open_tts_leaderboard(CloningClient)

    class MissingSummaryClient:
        def __init__(self, _url, *, verbose):
            assert verbose is False

        def predict(self, *_args, **_kwargs):
            return ({"datatype": ["number"], "value": _payload()},)

    with pytest.raises(TypeError, match="filter summary"):
        fetch_open_tts_leaderboard(MissingSummaryClient)


def test_fetch_accepts_a_language_averaged_over_a_subset_of_the_datasets():
    class FrenchClient:
        def __init__(self, _url, *, verbose):
            assert verbose is False

        def predict(self, *_args, **_kwargs):
            return _response(_payload(), datasets=DEFAULT_DATASETS[1:])

    assert len(fetch_open_tts_leaderboard(FrenchClient)) == 15


def test_fetch_requires_the_expected_language_choices():
    class MissingLanguageClient:
        view_api = _view_api(languages=tts.CORE_LANGUAGES)

        def __init__(self, _url, *, verbose):
            assert verbose is False

    with pytest.raises(ValueError, match="missing expected language choices"):
        tts.fetch_open_tts_leaderboards(MissingLanguageClient)


def test_fetches_english_core_language_and_per_language_views():
    languages = [*tts.CORE_LANGUAGES, "🇭🇰 Cantonese", *tts.LANGUAGE_BOARDS]
    multilingual_payload = _payload()
    for row in multilingual_payload["data"][5:]:
        row[0] = None
        row[2] = None
        row[3] = None
    requested = []

    class FakeClient:
        view_api = _view_api(languages=languages)

        def __init__(self, url, *, verbose):
            assert url == SPACE_APP_URL
            assert verbose is False

        def predict(
            self, *, version, search, langs, datasets, clone, category, api_name
        ):
            assert (version, search, datasets, clone, category, api_name) == (
                "latest",
                "",
                DEFAULT_DATASETS,
                False,
                "all",
                "/partial",
            )
            requested.append(langs)
            if langs == [DEFAULT_LANGUAGE]:
                return _response(_payload())
            if langs == list(tts.CORE_LANGUAGES):
                payload = multilingual_payload
            else:
                payload = _payload(4)
            return _response(payload, language=langs)

    leaderboards = tts.fetch_open_tts_leaderboards(FakeClient)

    assert set(leaderboards) == set(tts.METHODOLOGY_BY_DATASET)
    assert len(leaderboards[tts.DATASET_SLUG]) == 15
    assert len(leaderboards[tts.ALL_LANGUAGE_DATASET_SLUG]) == 5
    assert len(leaderboards["open-tts-leaderboard-hindi"]) == 4
    assert ["🇮🇳 Hindi"] in requested
    assert ["🇭🇰 Cantonese"] not in requested


def test_parser_rejects_truncated_or_noncontiguous_data():
    payload = _payload(14)
    try:
        parse_open_tts_leaderboard(payload)
    except ValueError as exc:
        assert "expected 15-100" in str(exc)
    else:
        raise AssertionError("truncated leaderboard was accepted")

    payload = _payload()
    payload["data"][-1][0] = 16
    try:
        parse_open_tts_leaderboard(payload)
    except ValueError as exc:
        assert "contiguous" in str(exc)
    else:
        raise AssertionError("noncontiguous leaderboard was accepted")


def test_parser_accepts_complete_ranked_subset_from_multilingual_view():
    payload = _payload()
    for row in payload["data"][5:8]:
        row[0] = None
        row[2] = None
        row[3] = None
    for row in payload["data"][8:]:
        row[0] = None

    entries = parse_open_tts_leaderboard(payload, min_ranked_entries=5)

    assert len(entries) == 5
    assert [entry.rank for entry in entries] == [1, 2, 3, 4, 5]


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
    task = Task(id=24, name="Text-to-Speech", slug="text-to-speech")
    dataset = Dataset(
        id=2_400, name="Open TTS Leaderboard", slug="open-tts-leaderboard"
    )
    all_language_dataset = Dataset(
        id=2_401,
        name="Open TTS Leaderboard - All Languages Average",
        slug="open-tts-leaderboard-all-languages",
    )
    wer = Metric(id=1, name="WER", direction="lower_is_better")
    rtfx = Metric(id=38, name="RTFx", direction="higher_is_better")
    paper = Paper(
        id=9,
        title="Model A",
        arxiv_id="2601.00001",
        source="arxiv",
        version="v1",
        is_latest_version=True,
    )
    session.add_all([task, dataset, all_language_dataset, wer, rtfx, paper])
    session.add_all(
        [
            TaskDataset(task_id=task.id, dataset_id=dataset.id),
            TaskDataset(task_id=task.id, dataset_id=all_language_dataset.id),
        ]
    )
    session.add_all(
        [
            TaskDatasetMetric(task_id=task.id, dataset_id=dataset.id, metric_id=wer.id),
            TaskDatasetMetric(
                task_id=task.id, dataset_id=dataset.id, metric_id=rtfx.id
            ),
            TaskDatasetMetric(
                task_id=task.id,
                dataset_id=all_language_dataset.id,
                metric_id=wer.id,
            ),
            TaskDatasetMetric(
                task_id=task.id,
                dataset_id=all_language_dataset.id,
                metric_id=rtfx.id,
            ),
        ]
    )
    session.commit()
    return session


def test_paper_backed_check_and_display_model_name():
    assert is_paper_backed(Paper(source="arxiv", arxiv_id="2601.00001"))
    assert is_paper_backed(
        Paper(source="external", source_url="https://x.org/report.pdf?dl=1")
    )
    assert is_paper_backed(
        Paper(
            source="external",
            title="Inflect v2",
            source_url="https://github.com/o/i/blob/main/docs/TECHNICAL_REPORT.md",
        )
    )
    assert not is_paper_backed(
        Paper(
            source="external",
            title="Kokoro-82M",
            source_url="https://huggingface.co/hexgrad/Kokoro-82M",
        )
    )
    assert (
        tts.display_model_name("inclusionAI/Ming-3.0-tts-0.5B") == "Ming-3.0-tts-0.5B"
    )
    assert tts.display_model_name("org/model-3 (variant)") == "model-3 (variant)"
    assert tts.display_model_name("Echo TTS 2") == "Echo TTS 2"


def test_reviewed_model_manifest_contains_only_arxiv_papers():
    assert tts.MODEL_PAPER_IDENTITIES
    assert all(
        identity.arxiv_id and identity.source_url is None
        for identity in tts.MODEL_PAPER_IDENTITIES.values()
    )


def test_benchmark_source_uses_space_creation_date():
    assert setup.SOURCE_DATE.isoformat() == "2026-09-07"


def test_setup_creates_english_and_all_language_benchmarks(monkeypatch):
    session = _session()
    session.query(TaskDatasetMetric).delete()
    session.query(TaskDataset).delete()
    session.query(Dataset).delete()
    session.commit()

    @contextmanager
    def session_local():
        yield session

    monkeypatch.setattr(
        setup, "db_manager", SimpleNamespace(session_local=session_local)
    )
    monkeypatch.setattr(
        setup.ExternalResourceService,
        "add_external_resource",
        lambda _self, _payload, *, commit: SimpleNamespace(paper=SimpleNamespace(id=9)),
    )

    setup.main()

    datasets = {dataset.slug: dataset for dataset in session.query(Dataset).all()}
    assert set(datasets) == set(tts.METHODOLOGY_BY_DATASET)
    assert len(datasets) == 23
    assert all(dataset.introducing_paper_id == 9 for dataset in datasets.values())
    hindi = datasets["open-tts-leaderboard-hindi"]
    assert hindi.name == "Open TTS Leaderboard (Hindi)"
    english = datasets[tts.DATASET_SLUG]
    assert english.parent_dataset_id is None
    assert {
        dataset.parent_dataset_id
        for slug, dataset in datasets.items()
        if slug != tts.DATASET_SLUG
    } == {english.id}
    assert hindi.url == f"{SPACE_SOURCE_URL}?languages=hi"
    assert datasets[tts.DATASET_SLUG].url == SPACE_SOURCE_URL
    assert session.query(TaskDataset).count() == 23
    assert session.query(TaskDatasetMetric).count() == 46


def test_parser_keeps_the_best_rank_of_a_model_listed_twice():
    payload = _payload()
    payload["data"][9][1] = payload["data"][4][1].replace("model-5 (variant)", "Mira")

    entries = parse_open_tts_leaderboard(payload)

    assert len(entries) == 14
    assert [e.rank for e in entries if e.model_id == "org/model-5"] == [5]

    payload["data"][9][0] = 5
    try:
        parse_open_tts_leaderboard(payload)
    except ValueError as exc:
        assert "duplicate ranks" in str(exc)
    else:
        raise AssertionError("duplicate rank was accepted")


ENGLISH, ALL_LANGUAGES = tts.BOARDS[0], tts.BOARDS[1]
REVIEWED = {
    model_id: ModelIdentity(model_id, arxiv_id="2601.00001", is_open=True)
    for model_id in ("org/model-a", "org/model-a-v2")
}


def _lanes_session():
    session = board_session(
        (replace(ENGLISH, identities=REVIEWED), ALL_LANGUAGES), {9: "2601.00001"}
    )
    session.add(
        Paper(
            id=10,
            title="Model B",
            source="external",
            source_url="https://huggingface.co/org/model-b",
            version="v1",
            is_latest_version=True,
        )
    )
    session.add(
        Paper(
            id=11,
            title="Model C: Technical Report",
            source="arxiv",
            arxiv_id="2601.00011",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 10, 11)
    session.commit()
    return session


def _sync(session, entries, *, board=ENGLISH, commit=True):
    return LiveLeaderboardSyncService(
        session, replace(board, identities=REVIEWED, min_selected=1)
    ).sync(tts.leaderboard_entries(entries), commit=commit)


def test_lanes_cover_every_published_view():
    sync = BOARD_SYNCS["sync_open_tts"]
    assert [board.dataset_slug for board in sync.boards] == list(
        tts.METHODOLOGY_BY_DATASET
    )
    assert all(board.lower_is_better for board in sync.boards)
    assert ENGLISH.min_selected == 5 and ALL_LANGUAGES.min_selected == 1


def test_entries_keep_curated_names_hub_links_and_both_metrics():
    (reviewed, auto) = tts.leaderboard_entries(
        [
            OpenTtsEntry(
                "Qwen/Qwen3-Omni-30B-A3B-Instruct", "Qwen3 Omni", 1, 1.2, 5, True
            ),
            OpenTtsEntry("org/model-3", "org/model-3 (variant)", 2, 2.5, 7.5, True),
        ]
    )
    assert (reviewed.name, reviewed.key, reviewed.value) == (
        "Qwen3-Omni 30B-A3B",
        "Qwen/Qwen3-Omni-30B-A3B-Instruct",
        1.2,
    )
    assert (auto.name, auto.model.name, auto.lab) == (
        "model-3 (variant)",
        "org/model-3 (variant)",
        "org",
    )
    assert auto.extra_metrics == {tts.RTFX_METRIC: 7.5}
    assert auto.hf_model_url == "https://huggingface.co/org/model-3"


def test_engine_revises_legacy_rows_by_hub_id_and_keeps_hand_rows():
    session = _lanes_session()
    legacy = legacy_row(
        ENGLISH,
        9,
        "Model A",
        hf_model_url="https://huggingface.co/org/model-a",
        methodology=(
            "Managed by the Papers with Code Open TTS live sync. Upstream rank 1; "
            "English macro-average; fetched 2026-11-30T00:00:00+00:00."
        ),
        metrics={tts.WER_METRIC: 2.0, tts.RTFX_METRIC: 10.0},
    )
    gone = legacy_row(
        ENGLISH,
        9,
        "Gone",
        hf_model_url="https://huggingface.co/org/gone",
        methodology="Managed by the Papers with Code Open TTS live sync. Upstream rank 2.",
        metrics={tts.WER_METRIC: 3.0, tts.RTFX_METRIC: 10.0},
    )
    hand = legacy_row(
        ENGLISH,
        9,
        "Model A hand",
        methodology="Official snapshot.",
        metrics={tts.WER_METRIC: 0.5},
    )
    session.add_all([legacy, gone, hand])
    session.commit()
    legacy_id = legacy.id

    stats = _sync(
        session, [OpenTtsEntry("org/model-a", "Model A", 1, 1.25, 12.5, True)]
    )

    assert (stats.matched, stats.created, stats.deleted) == (1, 0, ["Gone"])
    rows = rows_by_name(session)
    assert rows["Model A"].id == legacy_id
    assert rows["Model A"].metrics == {
        tts.WER_METRIC: 1.25,
        tts.RTFX_METRIC: 12.5,
    }
    assert rows["Model A hand"].methodology == "Official snapshot."


def test_auto_matches_publish_only_paper_backed_models():
    session = _lanes_session()

    stats = _sync(
        session,
        [
            OpenTtsEntry("org/model-a", "Model A", 1, 1.25, 12.5, True),
            OpenTtsEntry("org/model-b", "Model B", 2, 1.5, 9.0, True),
            OpenTtsEntry("org/model-c", "Model C", 3, 1.75, 8.0, True),
            OpenTtsEntry("org/unknown", "Unknown TTS", 4, 2.0, 7.0, True),
        ],
    )

    assert stats.auto_matched == ["Model C"]
    assert stats.not_paper_backed == ["Model B"]
    assert stats.unreviewed == ["Unknown TTS"]
    rows = rows_by_name(session)
    assert set(rows) == {"Model A", "Model C"}
    assert rows["Model C"].hf_model_url == "https://huggingface.co/org/model-c"
    assert session.query(ModelReleaseSignal).one().model_name == "Unknown TTS"


def test_lower_error_rate_wins_when_two_entries_share_a_row():
    session = _lanes_session()

    _sync(
        session,
        [
            OpenTtsEntry("org/model-a", "Model A", 2, 2.5, 12.5, True),
            OpenTtsEntry("org/model-a-v2", "Model A", 1, 1.5, 9.0, True),
        ],
    )

    (row,) = session.query(Evaluation).all()
    assert (row.model_name, row.metrics[tts.WER_METRIC]) == ("Model A", 1.5)
    assert row.hf_model_url == "https://huggingface.co/org/model-a-v2"


def test_each_lane_is_its_own_board_and_dry_runs_roll_back():
    session = _lanes_session()
    entry = OpenTtsEntry("org/model-a", "Model A", 1, 1.25, 12.5, True)

    _sync(session, [entry])
    _sync(session, [replace(entry, wer=3.5)], board=ALL_LANGUAGES)
    stats = _sync(session, [replace(entry, wer=0.5)], commit=False)

    assert stats.changed == 1
    rows = session.query(Evaluation).order_by(Evaluation.dataset_id).all()
    assert [(row.dataset_id, row.metrics[tts.WER_METRIC]) for row in rows] == [
        (DATASET_ID, 1.25),
        (DATASET_ID + 1, 3.5),
    ]
