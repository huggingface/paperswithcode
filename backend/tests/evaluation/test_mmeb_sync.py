"""Contract and engine tests for the official MMEB-v2/v3 leaderboard sync."""

import json
import sqlite3
from dataclasses import replace
from datetime import date
from pathlib import Path

import httpx
import pytest

from backend.models.database import (
    Evaluation,
    HfArtifact,
    ModelReleaseSignal,
    Paper,
    PaperHfArtifact,
    PaperProjectPage,
    PaperRepository,
    ProjectPage,
    Repository,
)
from backend.services.leaderboard_sync.boards import BOARD_SYNCS
from backend.services.leaderboard_sync.engine import LiveLeaderboardSyncService
from backend.services.leaderboard_sync.mmeb import (
    BOARDS,
    MMEB_CONFIG_URL,
    MMEB_SPACE_URL,
    MmebEntry,
    _lab,
    feed,
    fetch_mmeb_leaderboard,
    leaderboard_entries,
    parse_mmeb_leaderboard,
    resolver,
)
from backend.tests.evaluation.live_board_db import (
    DATASET_ID,
    board_session,
    legacy_row,
    rows_by_name,
)
from backend.tests.evaluation.model_evidence import add_release_evidence

sqlite3.register_adapter(list, json.dumps)

V2, V3 = BOARDS["v2"], BOARDS["v3"]
DATASET_IDS = {"v2": DATASET_ID, "v3": DATASET_ID + 1}
LEGACY_HEAD = (
    "Managed by the Papers with Code MMEB live sync. Official Overall-V2 "
    "aggregate from the MMEB leaderboard Space; source rank 2; fetched "
    "2026-11-01T12:00:00+00:00. Only rows with one unambiguous local "
    "paper/resource match are synchronized."
)
EXTRA_TABLES = (
    Repository.__table__,
    PaperRepository.__table__,
    ProjectPage.__table__,
    PaperProjectPage.__table__,
)


def _component(component_id: int, headers: list[str], score_column: str) -> dict:
    rows = []
    for index in range(50):
        row = [
            index + 1,
            (
                '<a href="https://huggingface.co/example/model-'
                f'{index}">Model {index}</a>'
            ),
            1.5,
            "26-08-20",
        ]
        row.extend(70.0 + index / 100 for _ in headers[4:])
        rows.append(row)
    assert score_column in headers
    return {
        "id": component_id,
        "type": "dataframe",
        "props": {"value": {"headers": headers, "data": rows}},
    }


def _payload() -> dict:
    return {
        "version": "5.9.1",
        "components": [
            _component(
                20,
                [
                    "Rank",
                    "Models",
                    "Size(B)",
                    "Date",
                    "V3 (190)",
                    "V2 (78)",
                    "V1 (36)",
                    "Text (53)",
                    "Audio (11)",
                    "Agent (47)",
                    "Image (37)",
                    "Video (18)",
                    "Visdoc (24)",
                ],
                "V3 (190)",
            ),
            _component(
                26,
                [
                    "Rank",
                    "Models",
                    "Size(B)",
                    "Date",
                    "V2 (78)",
                    "Image-V2 (36)",
                    "Video (18)",
                    "Visdoc (24)",
                ],
                "V2 (78)",
            ),
            _component(
                27,
                ["Rank", "Models", "Size(B)", "Date", "Image (37)", "Image-V2 (36)"],
                "Image (37)",
            ),
        ],
    }


def _entry(
    model_name: str,
    model_url: str,
    *,
    hf_model_url: str | None = None,
    is_open: bool = False,
    scores: dict | None = None,
) -> MmebEntry:
    return MmebEntry(
        model_name=model_name,
        model_url=model_url,
        total_params=1_500_000_000,
        reported_on=date(2026, 8, 20),
        scores=scores or {"v2": 72.5, "v3": 55.0},
        ranks={"v2": 2, "v3": 1},
        is_open=is_open,
        hf_model_url=hf_model_url,
    )


def _hub(model_name: str, repo_id: str) -> MmebEntry:
    url = f"https://huggingface.co/{repo_id}"
    return _entry(model_name, url, hf_model_url=url, is_open=True)


def _session():
    session = board_session(
        (V2, V3),
        {
            1: "2601.00001",
            2: "https://example.com/hub-model",
            3: "https://example.com/eval-model",
            4: "https://example.com/git-model",
            5: "https://example.com/project-model",
            6: "https://blog.example/model",
            7: "https://example.com/twin-a",
            8: "https://example.com/twin-b",
        },
        extra_tables=EXTRA_TABLES,
    )
    artifact = HfArtifact(
        kind="model",
        repo_id="hub-lab/hub-model",
        url="https://huggingface.co/hub-lab/hub-model",
    )
    repositories = [
        Repository(url="https://github.com/git-lab/git-model"),
        Repository(url="https://github.com/twin/twin"),
    ]
    page = ProjectPage(url="https://project.example/model")
    session.add_all([artifact, *repositories, page])
    session.flush()
    session.add_all(
        [
            PaperHfArtifact(paper_id=2, hf_artifact_id=artifact.id),
            PaperRepository(paper_id=4, repository_id=repositories[0].id),
            PaperRepository(paper_id=7, repository_id=repositories[1].id),
            PaperRepository(paper_id=8, repository_id=repositories[1].id),
            PaperProjectPage(paper_id=5, project_page_id=page.id),
            Evaluation(
                paper_id=3,
                task_id=13,
                dataset_id=DATASET_IDS["v2"],
                model_name="Eval Model (other metric)",
                metrics={"Other": 1.0},
                best_metric="Other",
                hf_model_url="https://huggingface.co/eval-lab/eval-model",
            ),
        ]
    )
    session.commit()
    return session


def _linked_entries() -> list[MmebEntry]:
    return [
        _entry("Arxiv Model", "https://arxiv.org/abs/2601.00001"),
        _hub("Hub Model", "hub-lab/hub-model"),
        _hub("Eval Model", "eval-lab/eval-model"),
        _entry("Git Model", "https://github.com/Git-Lab/git-model", is_open=True),
        _entry("Project Model", "https://project.example/model"),
        _entry("Blog Model", "https://blog.example/model"),
    ]


def _sync(session, parsed: list[MmebEntry], version: str = "v2", *, commit=True):
    board = replace(BOARDS[version], resolve=resolver(parsed, version))
    return LiveLeaderboardSyncService(session, board).sync(
        leaderboard_entries(parsed, version), commit=commit
    )


def _managed(session, version: str) -> dict[str, Evaluation]:
    return {
        row.model_name: row
        for row in session.query(Evaluation).filter(
            Evaluation.dataset_id == DATASET_IDS[version],
            Evaluation.methodology.like(f"{V2.managed_prefix}%"),
        )
    }


def test_fetches_both_official_mmeb_overall_tables():
    payload = _payload()

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == MMEB_CONFIG_URL
        return httpx.Response(200, json=payload)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        entries = fetch_mmeb_leaderboard(version="v2", client=client)

    assert len(entries) == 50
    assert entries[0].model_name == "Model 0"
    assert entries[0].model_url == "https://huggingface.co/example/model-0"
    assert entries[0].hf_model_url == "https://huggingface.co/example/model-0"
    assert entries[0].total_params == 1_500_000_000
    assert entries[0].reported_on.isoformat() == "2026-08-20"
    assert entries[0].scores == {"v2": 70.0}


@pytest.mark.parametrize("version", ["v2", "v3"])
def test_feed_returns_the_version_board_with_engine_entries(version):
    payload = _payload()
    table = 1 if version == "v2" else 0
    score_column = 4
    payload["components"][table]["props"]["value"]["data"][49][score_column] = ""

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == MMEB_CONFIG_URL
        return httpx.Response(200, json=payload)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        [(board, entries)] = feed(version)(client)

    assert board.dataset_slug == f"mmeb-{version}"
    assert board.metric == BOARDS[version].metric
    assert board.resolve is not None
    assert len(entries) == 49
    first = entries[0]
    assert (first.name, first.value, first.lab) == ("Model 0", 70.0, "example")
    assert (first.evaluated_on, first.num_parameters, first.is_open) == (
        date(2026, 8, 20),
        1_500_000_000,
        True,
    )
    assert first.hf_model_url == "https://huggingface.co/example/model-0"
    assert first.detail == "source rank 1"


def test_parser_fails_closed_when_an_official_table_is_truncated():
    payload = _payload()
    payload["components"][1]["props"]["value"]["data"] = payload["components"][1][
        "props"
    ]["value"]["data"][:5]

    with pytest.raises(ValueError, match="expected at least 50"):
        parse_mmeb_leaderboard(payload, version="v2")


def test_parser_fails_closed_when_the_overall_column_is_renamed():
    payload = _payload()
    payload["components"][1]["props"]["value"]["headers"][4] = "V2 (80)"

    with pytest.raises(ValueError, match="headers not found"):
        parse_mmeb_leaderboard(payload, version="v2")


def test_v3_table_is_not_mistaken_for_the_v2_table():
    payload = _payload()
    del payload["components"][1]

    with pytest.raises(ValueError, match="headers not found"):
        parse_mmeb_leaderboard(payload, version="v2")


def test_parser_keeps_the_better_ranked_row_of_a_repeated_model():
    payload = _payload()
    rows = payload["components"][0]["props"]["value"]["data"]
    rows.append(rows[3].copy())
    rows[-1][0] = 51
    rows[-1][4] = 10.0
    rows.insert(0, rows[7].copy())
    rows[0][0] = 60
    rows[0][4] = 9.0

    v3 = {
        entry.model_name: entry
        for entry in parse_mmeb_leaderboard(payload, version="v3")
    }

    assert len(v3) == 50
    assert v3["Model 3"].ranks["v3"] == 4
    assert v3["Model 3"].scores["v3"] == 70.03
    assert v3["Model 7"].ranks["v3"] == 8
    assert v3["Model 7"].scores["v3"] == 70.07


def test_each_version_parses_independently():
    payload = _payload()
    payload["components"][0]["props"]["value"]["data"].append(
        payload["components"][0]["props"]["value"]["data"][0].copy()
    )
    payload["components"][0]["props"]["value"]["data"][-1][0] = 51
    payload["components"][0]["props"]["value"]["data"][-1][1] = "V3 only"

    v2 = parse_mmeb_leaderboard(payload, version="v2")
    v3 = parse_mmeb_leaderboard(payload, version="v3")

    assert len(v2) == 50
    assert len(v3) == 51


def test_entries_resolve_through_the_one_paper_their_link_points_to():
    session = _session()
    parsed = _linked_entries()

    stats = _sync(session, parsed)

    rows = _managed(session, "v2")
    assert {name: row.paper_id for name, row in rows.items()} == {
        "Arxiv Model": 1,
        "Hub Model": 2,
        "Eval Model": 3,
        "Git Model": 4,
        "Project Model": 5,
        "Blog Model": 6,
    }
    assert stats.created == 6
    arxiv = rows["Arxiv Model"]
    assert arxiv.metrics == {V2.metric: 72.5}
    assert (arxiv.num_parameters, arxiv.is_open) == (1_500_000_000, False)
    assert arxiv.evaluated_on == date(2026, 8, 20)
    assert arxiv.methodology.startswith(
        f'{V2.managed_prefix} Official leaderboard entry "Arxiv Model"'
    )
    assert rows["Git Model"].is_open is True
    hub = rows["Hub Model"]
    assert (hub.is_open, hub.hf_model_url) == (
        True,
        "https://huggingface.co/hub-lab/hub-model",
    )
    assert session.get(Paper, 2).hf_models == [
        "https://huggingface.co/hub-lab/hub-model"
    ]
    assert session.get(Paper, 3).hf_models == [
        "https://huggingface.co/eval-lab/eval-model"
    ]
    assert session.get(Paper, 1).hf_models in (None, [])

    second = _sync(session, parsed)

    assert (second.created, second.changed, second.deleted) == (0, 0, [])
    assert len(_managed(session, "v2")) == 6
    assert session.get(Paper, 2).hf_models == [
        "https://huggingface.co/hub-lab/hub-model"
    ]


def test_ambiguous_links_stay_unpublished_without_a_signal():
    session = _session()
    session.add(
        Paper(
            id=9,
            title="Twin Embed: Universal Multimodal Embeddings",
            source="external",
            source_url="https://example.com/twin-embed",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 9)
    session.commit()
    parsed = [
        *_linked_entries(),
        _entry("Twin Embed", "https://github.com/twin/twin", is_open=True),
    ]

    stats = _sync(session, parsed)

    assert stats.unreviewed == ["Twin Embed"]
    assert "Twin Embed" not in rows_by_name(session)
    assert session.query(ModelReleaseSignal).count() == 0


def test_unknown_models_match_announcements_or_become_radar_signals():
    session = _session()
    session.add(
        Paper(
            id=9,
            title="Introducing Nova Embed 2",
            source="external",
            source_url="https://example.com/nova-embed-2",
            version="v1",
            is_latest_version=True,
        )
    )
    add_release_evidence(session, 9)
    session.commit()
    parsed = [
        *_linked_entries(),
        _entry("Nova Embed 2", "https://github.com/nova-lab/nova-embed", is_open=True),
        _hub("Ghost-Embed-7B", "ghost-lab/Ghost-Embed-7B"),
    ]

    stats = _sync(session, parsed)

    assert "Nova Embed 2" in stats.auto_matched
    assert stats.unreviewed == ["Ghost-Embed-7B"]
    row = session.query(Evaluation).filter(Evaluation.paper_id == 9).one()
    assert (row.model_name, row.is_open) == ("Nova Embed 2", True)
    assert row.methodology.startswith(V2.managed_prefix)
    signal = session.query(ModelReleaseSignal).one()
    assert (signal.lab, signal.model_name) == ("ghost-lab", "Ghost-Embed-7B")

    second = _sync(session, parsed)

    assert (second.created, second.changed, second.deleted) == (0, 0, [])
    assert len(_managed(session, "v2")) == 7
    assert session.query(ModelReleaseSignal).one().sightings == 2


def test_legacy_rows_are_revised_in_place_and_unlisted_ones_retire():
    session = _session()
    session.add_all(
        [
            legacy_row(
                V2,
                1,
                "Arxiv Model",
                methodology=LEGACY_HEAD,
                metrics={V2.metric: 60.0},
                source_url=MMEB_SPACE_URL,
            ),
            legacy_row(
                V2, 1, "stale", methodology=LEGACY_HEAD, metrics={V2.metric: 10.0}
            ),
            legacy_row(
                V2,
                1,
                "manual",
                methodology="Human curated",
                metrics={V2.metric: 80.0},
            ),
        ]
    )
    session.commit()
    legacy_id = rows_by_name(session)["Arxiv Model"].id

    stats = _sync(session, _linked_entries())

    assert (stats.created, stats.changed, stats.deleted) == (5, 1, ["stale"])
    rows = rows_by_name(session)
    assert "stale" not in rows
    assert rows["Arxiv Model"].id == legacy_id
    assert rows["Arxiv Model"].metrics == {V2.metric: 72.5}
    assert rows["Arxiv Model"].evaluated_on == date(2026, 8, 20)
    assert (rows["manual"].methodology, rows["manual"].metrics) == (
        "Human curated",
        {V2.metric: 80.0},
    )


def test_versions_publish_to_independent_boards():
    session = _session()
    parsed = _linked_entries()
    _sync(session, parsed, "v2")
    v2_rows = {name: row.id for name, row in _managed(session, "v2").items()}

    stats = _sync(session, parsed[:5], "v3")

    v3_rows = _managed(session, "v3")
    assert stats.created == 5
    assert stats.deleted == []
    assert v3_rows["Arxiv Model"].metrics == {V3.metric: 55.0}
    assert {name: row.id for name, row in _managed(session, "v2").items()} == v2_rows

    again = _sync(session, parsed[1:], "v2")

    assert again.deleted == ["Arxiv Model"]
    assert set(_managed(session, "v3")) == set(v3_rows)


def test_coverage_guard_refuses_too_few_resolved_rows():
    session = _session()
    parsed = [
        *_linked_entries()[:4],
        *(_hub(f"Unlinked {index}", f"lab/unlinked-{index}") for index in range(40)),
    ]

    with pytest.raises(RuntimeError, match="resolved only 4 linked rows"):
        _sync(session, parsed)

    assert not _managed(session, "v2")
    assert session.get(Paper, 2).hf_models in (None, [])
    assert session.query(ModelReleaseSignal).count() == 0


def test_coverage_guard_refuses_losing_half_the_managed_rows():
    session = _session()
    session.add_all(
        legacy_row(
            V2, 1, f"old-{index}", methodology=LEGACY_HEAD, metrics={V2.metric: 50.0}
        )
        for index in range(13)
    )
    session.commit()

    with pytest.raises(RuntimeError, match="would publish 6 rows against 13"):
        _sync(session, _linked_entries())

    assert len(_managed(session, "v2")) == 13


def test_dry_run_rolls_back_evaluation_and_paper_changes():
    session = _session()

    stats = _sync(session, _linked_entries(), commit=False)

    assert stats.created == 6
    assert not _managed(session, "v2")
    assert session.get(Paper, 2).hf_models in (None, [])


def test_board_syncs_are_registered_per_version():
    for version in ("v2", "v3"):
        sync = BOARD_SYNCS[f"sync_mmeb_{version}"]
        assert sync.boards == (BOARDS[version],)
        assert len(sync.feeds) == 1
    assert (V2.dataset_slug, V3.dataset_slug) == ("mmeb-v2", "mmeb-v3")


def test_cron_lane_argument_names_the_job(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(".github/workflows").resolve()))
    from scripts.utils import live_leaderboard_job as job

    ran: list[tuple[str, bool]] = []

    class StubJob:
        def __init__(self, name: str, *, dry_run: bool = False):
            self.name, self.dry_run = name, dry_run

        def execute(self) -> bool:
            ran.append((self.name, self.dry_run))
            return False

    monkeypatch.setattr("sys.argv", ["sync_mmeb.py", "v3"])
    assert job.main("sync_mmeb", "doc", StubJob, lanes=("v2", "v3")) == 1
    assert ran == [("sync_mmeb_v3", False)]
    assert ran[0][0] in BOARD_SYNCS


@pytest.mark.parametrize(
    ("url", "lab"),
    [
        ("https://huggingface.co/ghost-lab/Ghost-Embed", "ghost-lab"),
        ("https://huggingface.co/spaces/ghost-lab/demo", "ghost-lab"),
        ("https://huggingface.co/blog/ghost-lab/ghost-embed", "ghost-lab"),
        ("https://huggingface.co/papers/2611.01234", ""),
        ("https://github.com/ghost-lab/ghost-embed", "ghost-lab"),
        ("https://arxiv.org/abs/2611.01234", ""),
        ("https://docs.octen.ai/embed", "docs.octen.ai"),
        ("", ""),
    ],
)
def test_lab_reads_the_publisher_from_a_model_link(url, lab):
    assert _lab(url) == lab
