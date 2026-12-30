"""Contract and engine tests for the living Open ASR English board."""

import json
import sqlite3
from types import SimpleNamespace

import httpx
import pytest
from huggingface_hub.errors import HfHubHTTPError

from backend.models.database import (
    Evaluation,
    Metric,
    ModelReleaseSignal,
    Paper,
    PaperTask,
)
from backend.services.leaderboard_sync import open_asr_board
from backend.services.leaderboard_sync.boards import BOARD_SYNCS
from backend.services.leaderboard_sync.engine import LiveLeaderboardSyncService
from backend.services.leaderboard_sync.open_asr_board import (
    ENGLISH_BOARD,
    LANGUAGE_BOARDS_BY_SLUG,
    _run_board,
    english_resolver,
    hub_paper,
)
from backend.services.leaderboard_sync.open_asr_language import (
    LANGUAGE_BOARDS,
    language_dataset_slug,
)
from backend.services.leaderboard_sync.open_asr import (
    SPACE_APP_URL,
    SPACE_SOURCE_URL,
    OpenAsrEntry,
    _model_identity_matches_paper,
    best_runtime_variants,
    default_table_inputs,
    display_model_names,
    fetch_open_asr_leaderboard,
    hub_model_id,
    parse_open_asr_leaderboard,
)
from backend.tests.evaluation.live_board_db import (
    DATASET_ID,
    TASK_ID,
    board_session,
    legacy_row,
    rows_by_name,
)
from backend.tests.evaluation.model_evidence import add_release_evidence

sqlite3.register_adapter(list, json.dumps)

DISTIL = "distil-whisper/distil-large-v3.5"
DISTIL_ARXIV = "2311.00430"
HEAD = "Managed by the Papers with Code Open ASR live sync."
ARK_TITLE = "Data-Efficient On-Policy Distillation for Automatic Speech Recognition"
ARK_ABSTRACT = "We study Ark-ASR, a 0.6B-parameter audio-conditioned model."


def _payload(count: int = 40):
    return {
        "headers": ["Rank", "model", "Average WER ⬇️", "RTFx ⬆️️", "License"],
        "data": [
            [
                rank,
                f'<a href="https://huggingface.co/org/model-{rank}">org/model-{rank}</a>',
                f"{4 + rank / 10:.1f}" + (" 🥇" if rank == 1 else ""),
                "NA" if rank == 1 else rank * 10,
                "Proprietary" if rank == 1 else "apache-2.0",
            ]
            for rank in range(1, count + 1)
        ],
    }


SPACE_DEFAULT_COLUMNS = ["AMI-Cleaned", "SPGISpeech"]


def _view_api(*, return_format, print_info, metadata=None):
    assert (return_format, print_info) == ("dict", False)
    defaults = {
        "version_id": "latest",
        "search": None,
        "types": ["Show proprietary (API) models"],
        "llm": False,
        "wer": list(SPACE_DEFAULT_COLUMNS),
        "entity": ["Average Entity Match ⬆️"],
        "metadata": ["RTFx ⬆️️"] if metadata is None else metadata,
        "size": 99.9,
        "by_entity": False,
    }
    parameters = [
        {"parameter_name": name, "parameter_default": value}
        for name, value in defaults.items()
    ]
    return {"named_endpoints": {"/_update_grouped_table": {"parameters": parameters}}}


def _hub_error() -> HfHubHTTPError:
    request = httpx.Request("GET", "https://huggingface.co/api/models/x")
    return HfHubHTTPError("not found", response=httpx.Response(404, request=request))


class StubHfApi:
    """Answers ``model_info`` from a map of Hub id to tags; others 404, and
    ids in ``timeouts`` time out."""

    def __init__(
        self,
        tags: dict[str, list[str]] | None = None,
        *,
        parameters: dict[str, int] | None = None,
        timeouts: tuple[str, ...] = (),
    ):
        self.tags = tags or {}
        self.parameters = parameters or {}
        self.timeouts = timeouts
        self.calls: list[str] = []

    def model_info(self, model_id, **_kwargs):
        self.calls.append(model_id)
        if model_id in self.timeouts:
            raise httpx.ReadTimeout("timed out")
        if model_id not in self.tags:
            raise _hub_error()
        safetensors = (
            {"total": self.parameters[model_id]}
            if model_id in self.parameters
            else None
        )
        return SimpleNamespace(
            id=model_id, tags=self.tags[model_id], safetensors=safetensors
        )


def _session(papers: dict[int, str] | None = None, *boards):
    session = board_session(
        (ENGLISH_BOARD, *boards),
        {
            1: DISTIL_ARXIV,
            2: "https://vendor.example/legacy-report.pdf",
            **(papers or {}),
        },
    )
    session.query(Metric).filter(
        Metric.name == "WER"
    ).one().direction = "lower_is_better"
    session.commit()
    return session


def _sync(session, entries: list[OpenAsrEntry], hf_api: StubHfApi | None = None):
    hf_api = hf_api or StubHfApi()
    board, published = _run_board(
        ENGLISH_BOARD, entries, english_resolver(lambda: hf_api)
    )
    return LiveLeaderboardSyncService(session, board).sync(published)


def _legacy(paper_id: int, model_id: str, rank: int = 1, **fields) -> Evaluation:
    return legacy_row(
        ENGLISH_BOARD,
        paper_id,
        fields.pop("model_name", model_id),
        methodology=(
            f"{HEAD} Upstream model {model_id}; rank {rank}; default Average WER; "
            "fetched 2026-11-01T12:00:00+00:00."
        ),
        metrics=fields.pop("metrics", {"WER": 9.0}),
        **fields,
    )


def test_default_inputs_follow_space_and_keep_license_once():
    class Client:
        view_api = staticmethod(_view_api)

    inputs = default_table_inputs(Client())
    assert inputs["wer"] == SPACE_DEFAULT_COLUMNS
    assert inputs["metadata"] == ["RTFx ⬆️️", "License"]

    class LicensedClient:
        @staticmethod
        def view_api(**kwargs):
            return _view_api(**kwargs, metadata=["License", "RTFx ⬆️️"])

    assert default_table_inputs(LicensedClient())["metadata"] == [
        "License",
        "RTFx ⬆️️",
    ]


def test_default_inputs_reject_a_malformed_column_default():
    class Client:
        @staticmethod
        def view_api(**kwargs):
            return _view_api(**kwargs, metadata="RTFx")

    with pytest.raises(TypeError, match="metadata"):
        default_table_inputs(Client())


def test_parse_and_fetch_public_leaderboard_contract():
    payload = _payload()

    class FakeClient:
        def __init__(self, url, *, verbose):
            assert url == SPACE_APP_URL
            assert verbose is False

        view_api = staticmethod(_view_api)

        def predict(self, *, api_name, **inputs):
            assert api_name == "/_update_grouped_table"
            assert inputs == {
                "version_id": "latest",
                "search": "",
                "types": [
                    "Show proprietary (API) models",
                    "Show (known) ensemble models",
                ],
                "llm": False,
                "wer": SPACE_DEFAULT_COLUMNS,
                "entity": ["Average Entity Match ⬆️"],
                "metadata": ["RTFx ⬆️️", "License"],
                "size": 99.9,
                "by_entity": False,
            }
            return {
                "datatype": ["str", "str", "markdown", "number", "number"],
                "value": payload,
            }

    entries = fetch_open_asr_leaderboard(FakeClient)
    assert entries[0] == OpenAsrEntry("org/model-1", 1, 4.1, None, False)
    assert entries[1] == OpenAsrEntry("org/model-2", 2, 4.2, 20.0, True)


def test_fetch_accepts_table_and_plot_update_tuple():
    payload = _payload()

    class FakeClient:
        def __init__(self, url, *, verbose):
            pass

        view_api = staticmethod(_view_api)

        def predict(self, **_kwargs):
            table = {"datatype": ["str"], "value": payload}
            plot = {"value": {"type": "plotly", "plot": "{}"}}
            return (table, plot)

    entries = fetch_open_asr_leaderboard(FakeClient)
    assert len(entries) == 40
    assert entries[0] == OpenAsrEntry("org/model-1", 1, 4.1, None, False)


def test_parser_rejects_truncated_or_noncontiguous_data():
    with pytest.raises(ValueError, match="expected 40-150"):
        parse_open_asr_leaderboard(_payload(10))
    payload = _payload()
    payload["data"][-1][0] = 41
    with pytest.raises(ValueError, match="contiguous"):
        parse_open_asr_leaderboard(payload)


def test_parse_ignores_open_weights_badge_after_model_link():
    payload = _payload()
    payload["data"][3][1] += ' <span title="Open weights">🤗</span>'

    entries = parse_open_asr_leaderboard(payload)

    assert entries[3].model_id == "org/model-4"


def test_model_identity_requires_family_and_exact_size_or_version():
    assert _model_identity_matches_paper("org/ARK-ASR-0.6B", ARK_TITLE, ARK_ABSTRACT)
    assert not _model_identity_matches_paper("org/ARK-ASR-3B", ARK_TITLE, ARK_ABSTRACT)
    assert not _model_identity_matches_paper(
        "org/Audio8-ASR-0.1B", ARK_TITLE, ARK_ABSTRACT
    )
    assert not _model_identity_matches_paper(
        "org/ARK-ASR-0.6B-v2", ARK_TITLE, ARK_ABSTRACT
    )


def test_display_names_drop_org_and_hf_suffix_but_keep_runtime_and_collisions():
    entries = [
        OpenAsrEntry("Qwen/Qwen3-ASR-1.7B-hf", 1, 5.4, None, True),
        OpenAsrEntry("microsoft/VibeVoice-ASR-HF", 2, 8.1, None, True),
        OpenAsrEntry("nvidia/parakeet-tdt-0.6b-v2 (fast-gpu-asr)", 3, 6.0, None, True),
        OpenAsrEntry("sophea/asr-k1 (preview)", 4, 5.2, None, False),
        OpenAsrEntry("a/same-model", 5, 7.0, None, True),
        OpenAsrEntry("b/same-model-hf", 6, 7.1, None, True),
    ]

    assert display_model_names(entries) == {
        "Qwen/Qwen3-ASR-1.7B-hf": "Qwen3-ASR-1.7B",
        "microsoft/VibeVoice-ASR-HF": "VibeVoice-ASR",
        "nvidia/parakeet-tdt-0.6b-v2 (fast-gpu-asr)": (
            "parakeet-tdt-0.6b-v2 (fast-gpu-asr)"
        ),
        "sophea/asr-k1 (preview)": "Sophea ASR K1 (preview)",
        "a/same-model": "a/same-model",
        "b/same-model-hf": "b/same-model-hf",
    }


def test_hub_model_id_and_runtime_variants_keep_the_lowest_wer():
    assert hub_model_id("org/model (fast-gpu-asr)") == "org/model"
    assert hub_model_id("org/model") == "org/model"
    kept, dropped = best_runtime_variants(
        [
            OpenAsrEntry("org/model", 1, 5.5, 300.0, True),
            OpenAsrEntry("org/model (gpu)", 2, 5.0, 900.0, True),
            OpenAsrEntry("other/model", 3, 6.0, None, True),
        ]
    )
    assert [entry.model_id for entry in kept] == ["org/model (gpu)", "other/model"]
    assert dropped == ["org/model"]


def test_boards_rank_by_wer_with_rtfx_secondary_and_feed_order():
    sync = BOARD_SYNCS["sync_open_asr"]
    assert sync.feeds == (open_asr_board.fetch_english, open_asr_board.fetch_languages)
    assert [board.dataset_slug for board in sync.boards] == [
        "open-asr-leaderboard",
        *(language_dataset_slug(label) for label in LANGUAGE_BOARDS),
    ]
    assert set(LANGUAGE_BOARDS_BY_SLUG) == {
        language_dataset_slug(label) for label in LANGUAGE_BOARDS
    }
    for board in sync.boards:
        assert (board.metric, board.extra_metrics) == ("WER", ("RTFx",))
        assert board.lower_is_better
        assert board.paper_backed_only
        assert board.url == SPACE_SOURCE_URL


def test_fetch_english_keys_entries_by_hub_id(monkeypatch):
    monkeypatch.setattr(
        open_asr_board,
        "fetch_open_asr_leaderboard",
        lambda: [
            OpenAsrEntry(f"{DISTIL} (gpu)", 1, 6.0, 100.0, True),
            OpenAsrEntry(DISTIL, 2, 6.5, 50.0, True),
            OpenAsrEntry("vendor/api", 3, 7.0, None, False),
        ],
    )

    [(board, entries)] = open_asr_board.fetch_english()

    assert board.dataset_slug == "open-asr-leaderboard"
    assert board.resolve is not None and board.legacy_key is not None
    assert set(board.identities) == {DISTIL}
    assert board.identities[DISTIL].arxiv_id == DISTIL_ARXIV
    assert [(e.name, e.upstream_id, e.value) for e in entries] == [
        ("distil-large-v3.5 (gpu)", DISTIL, 6.0),
        ("api", "vendor/api", 7.0),
    ]
    assert entries[0].extra_metrics == {"RTFx": 100.0}
    assert entries[0].hf_model_url == f"https://huggingface.co/{DISTIL}"
    assert (entries[1].extra_metrics, entries[1].hf_model_url) == ({}, None)


def test_legacy_rows_are_revised_in_place_and_stale_rows_deleted():
    session = _session()
    reviewed = _legacy(1, "Distil-Whisper/Distil-Large-v3.5 (gpu)", rank=2, id=10)
    kept = _legacy(2, "vendor/legacy", id=11, model_name="Legacy")
    gone = _legacy(1, "gone/model", rank=3, id=12)
    manual = legacy_row(
        ENGLISH_BOARD,
        1,
        "Manual paper result",
        methodology="Human curated",
        metrics={"WER": 3.0},
        source_url=None,
    )
    session.add_all([reviewed, kept, gone, manual])
    session.commit()
    entries = [
        OpenAsrEntry("vendor/legacy", 1, 5.0, None, False),
        OpenAsrEntry(DISTIL, 2, 6.0, 100.0, True),
        OpenAsrEntry("vendor/unmatched", 3, 7.0, 50.0, False),
    ]

    stats = _sync(session, entries)

    assert (stats.created, stats.changed, stats.deleted) == (0, 2, ["gone/model"])
    assert stats.unreviewed == ["unmatched"]
    rows = rows_by_name(session)
    assert set(rows) == {"legacy", "distil-large-v3.5", "Manual paper result"}
    distil = rows["distil-large-v3.5"]
    assert (distil.id, distil.paper_id) == (10, 1)
    assert distil.metrics == {"WER": 6.0, "RTFx": 100.0}
    assert distil.methodology.startswith(
        f'{HEAD} Official leaderboard entry "distil-large-v3.5" '
        f"[upstream id {DISTIL}]: upstream rank 2, listed at {SPACE_SOURCE_URL}."
    )
    assert distil.source_url == SPACE_SOURCE_URL
    legacy = rows["legacy"]
    assert (legacy.id, legacy.paper_id, legacy.metrics) == (11, 2, {"WER": 5.0})
    assert "[upstream id vendor/legacy]" in legacy.methodology
    assert [
        (name, rows[name].best_rank)
        for name in ("Manual paper result", "legacy", "distil-large-v3.5")
    ] == [("Manual paper result", 1), ("legacy", 2), ("distil-large-v3.5", 3)]
    assert rows["Manual paper result"].methodology == "Human curated"
    signal = session.query(ModelReleaseSignal).one()
    assert (signal.lab, signal.model_name) == ("vendor", "unmatched")

    again = _sync(session, entries)

    assert (again.created, again.changed, again.deleted) == (0, 0, [])
    assert {row.id for row in session.query(Evaluation)} == {
        10,
        11,
        manual.id,
    }


def test_reviewed_model_moves_to_its_arxiv_paper():
    session = _session()
    session.add(_legacy(2, DISTIL, id=20))
    session.commit()

    stats = _sync(session, [OpenAsrEntry(DISTIL, 1, 6.0, None, True)])

    assert stats.moved == ["distil-large-v3.5"]
    row = session.query(Evaluation).one()
    assert (row.id, row.paper_id) == (20, 1)


def test_new_best_runtime_variant_takes_over_the_legacy_row():
    session = _session()
    session.add(_legacy(2, "Vendor/Echo", id=77, model_name="echo"))
    session.commit()

    stats = _sync(
        session,
        [
            OpenAsrEntry("vendor/echo (gpu)", 1, 5.0, 900.0, True),
            OpenAsrEntry("vendor/echo", 2, 5.5, 300.0, True),
        ],
    )

    assert (stats.created, stats.deleted) == (0, [])
    row = session.query(Evaluation).one()
    assert (row.id, row.paper_id, row.model_name) == (77, 2, "echo (gpu)")
    assert row.metrics == {"WER": 5.0, "RTFx": 900.0}
    assert "[upstream id vendor/echo]" in row.methodology


def test_row_id_survives_a_change_of_best_runtime_variant():
    session = _session()
    session.add(_legacy(2, "vendor/echo", id=77, model_name="echo"))
    session.commit()
    _sync(session, [OpenAsrEntry("vendor/echo", 1, 5.5, 300.0, True)])

    stats = _sync(
        session,
        [
            OpenAsrEntry("vendor/echo", 1, 5.5, 300.0, True),
            OpenAsrEntry("vendor/echo (gpu)", 2, 5.0, 900.0, True),
        ],
    )

    assert (stats.created, stats.deleted, stats.renamed) == (0, [], 1)
    row = session.query(Evaluation).one()
    assert (row.id, row.model_name) == (77, "echo (gpu)")
    assert row.metrics == {"WER": 5.0, "RTFx": 900.0}

    back = _sync(session, [OpenAsrEntry("vendor/echo", 1, 5.4, 310.0, True)])

    assert (back.created, back.deleted) == (0, [])
    row = session.query(Evaluation).one()
    assert (row.id, row.model_name, row.metrics) == (
        77,
        "echo",
        {"WER": 5.4, "RTFx": 310.0},
    )


def test_hub_arxiv_tag_binds_only_a_local_paper_that_names_the_model():
    session = _session({3: "2605.28139"})
    paper = session.get(Paper, 3)
    paper.title, paper.abstract = ARK_TITLE, ARK_ABSTRACT
    session.commit()
    hf_api = StubHfApi(
        {
            "org/ARK-ASR-0.6B": ["arxiv:2605.28139", "asr"],
            "org/ARK-ASR-3B": ["arxiv:2605.28139"],
            "org/new-asr": ["arxiv:2699.00001"],
        }
    )
    entries = [
        OpenAsrEntry("org/ARK-ASR-0.6B (gpu)", 1, 5.5, 200.0, True),
        OpenAsrEntry("org/ARK-ASR-3B", 2, 5.8, None, True),
        OpenAsrEntry("org/new-asr", 3, 6.0, None, True),
    ]

    stats = _sync(session, entries, hf_api)

    assert stats.auto_matched == ["ARK-ASR-0.6B (gpu)"]
    assert sorted(stats.unreviewed) == ["ARK-ASR-3B", "new-asr"]
    assert set(hf_api.calls) == {"org/ARK-ASR-0.6B", "org/ARK-ASR-3B", "org/new-asr"}
    assert session.query(Paper).count() == 3
    row = session.query(Evaluation).one()
    assert (row.paper_id, row.metrics) == (3, {"WER": 5.5, "RTFx": 200.0})
    assert row.hf_model_url == "https://huggingface.co/org/ARK-ASR-0.6B"
    task_link = session.query(PaperTask).filter(PaperTask.paper_id == 3).one()
    assert (task_link.task_id, task_link.source) == (TASK_ID, "auto")
    session.expire_all()
    assert session.get(Paper, 3).hf_models == [
        "https://huggingface.co/org/ARK-ASR-0.6B"
    ]

    again = _sync(session, entries, hf_api)

    assert (again.created, again.changed) == (0, 0)
    session.expire_all()
    assert session.get(Paper, 3).hf_models == [
        "https://huggingface.co/org/ARK-ASR-0.6B"
    ]


def test_hub_paper_rejects_several_tags_and_hub_errors():
    session = _session({3: "2605.28139"})
    paper = session.get(Paper, 3)
    paper.title, paper.abstract = ARK_TITLE, ARK_ABSTRACT
    session.commit()
    hf_api = StubHfApi({"org/ARK-ASR-0.6B": ["arxiv:2605.28139", "arxiv:2601.21337"]})

    assert hub_paper(session, hf_api, "org/ARK-ASR-0.6B") is None
    assert hub_paper(session, hf_api, "org/missing") is None


def test_hub_timeouts_count_as_no_paper_and_parameter_counts_are_kept():
    session = _session({3: "2605.28139"})
    paper = session.get(Paper, 3)
    paper.title, paper.abstract = ARK_TITLE, ARK_ABSTRACT
    session.commit()
    hf_api = StubHfApi(
        {"org/ARK-ASR-0.6B": ["arxiv:2605.28139"]},
        parameters={"org/ARK-ASR-0.6B": 600_000_000},
        timeouts=("org/slow-asr",),
    )

    stats = _sync(
        session,
        [
            OpenAsrEntry("org/ARK-ASR-0.6B", 1, 5.5, None, True),
            OpenAsrEntry("org/slow-asr", 2, 6.0, None, True),
        ],
        hf_api,
    )

    assert (stats.auto_matched, stats.unreviewed) == (["ARK-ASR-0.6B"], ["slow-asr"])
    assert session.query(Evaluation).one().num_parameters == 600_000_000


def test_ambiguous_or_failing_hub_lookups_fall_back_to_the_catalog():
    session = _session(
        {
            3: "https://example.com/scribe-v3.pdf",
            4: "2605.28139",
            5: "2601.21337",
        }
    )
    session.get(Paper, 3).title = "Introducing Scribe v3"
    session.get(Paper, 4).title = "Ear-2 speech recognition"
    add_release_evidence(session, 3)
    session.commit()
    hf_api = StubHfApi({"other-lab/Ear-2": ["arxiv:2605.28139", "arxiv:2601.21337"]})

    stats = _sync(
        session,
        [
            OpenAsrEntry("vendor/scribe-v3", 1, 4.1, None, False),
            OpenAsrEntry("other-lab/Ear-2", 2, 4.9, None, True),
        ],
        hf_api,
    )

    assert stats.auto_matched == ["scribe-v3"]
    assert stats.unreviewed == ["Ear-2"]
    row = session.query(Evaluation).one()
    assert (row.paper_id, row.model_name, row.metrics) == (
        3,
        "scribe-v3",
        {"WER": 4.1},
    )
    assert session.get(Paper, 4).hf_models in (None, [])
    signal = session.query(ModelReleaseSignal).one()
    assert (signal.lab, signal.model_name) == ("other-lab", "Ear-2")


def test_models_without_a_paper_backed_paper_are_not_published():
    session = _session({3: "https://huggingface.co/vendor/card-only"})
    session.get(Paper, 3).title = "Card only"
    session.add(_legacy(3, "vendor/card-only", id=30, model_name="card-only"))
    session.add(_legacy(1, DISTIL, rank=2, id=31))
    session.commit()

    stats = _sync(
        session,
        [
            OpenAsrEntry("vendor/card-only", 1, 4.0, None, False),
            OpenAsrEntry(DISTIL, 2, 6.0, None, True),
        ],
    )

    assert stats.not_paper_backed == ["card-only"]
    assert stats.matched == 1
    assert session.get(Evaluation, 31).metrics == {"WER": 6.0}
    assert stats.deleted == ["card-only"]
    assert session.get(Evaluation, 30) is None


def test_hand_written_rows_are_adopted_only_by_display_name_on_the_same_paper():
    session = _session()
    adopted = legacy_row(
        ENGLISH_BOARD,
        1,
        "distil-large-v3.5",
        methodology="Paper Table 2",
        metrics={"WER": 7.0},
        source_url=None,
    )
    other_name = legacy_row(
        ENGLISH_BOARD, 1, "Distil large", methodology="Curated", metrics={"WER": 7.5}
    )
    other_paper = legacy_row(
        ENGLISH_BOARD,
        2,
        "distil-large-v3.5",
        methodology="Curated",
        metrics={"WER": 8.0},
    )
    session.add_all([adopted, other_name, other_paper])
    session.commit()

    stats = _sync(session, [OpenAsrEntry(DISTIL, 1, 6.0, 100.0, True)])

    assert (stats.created, stats.adopted) == (0, 1)
    assert adopted.metrics == {"WER": 6.0, "RTFx": 100.0}
    assert adopted.methodology.startswith(f"{HEAD} Official leaderboard entry")
    assert adopted.methodology.endswith(" Paper Table 2")
    assert adopted.source_url == SPACE_SOURCE_URL
    assert (other_name.methodology, other_name.metrics) == ("Curated", {"WER": 7.5})
    assert (other_paper.methodology, other_paper.metrics) == ("Curated", {"WER": 8.0})
    assert session.query(Evaluation).count() == 3
    assert {row.dataset_id for row in session.query(Evaluation)} == {DATASET_ID}
