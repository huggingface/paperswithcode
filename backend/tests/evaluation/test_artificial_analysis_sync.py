"""Feed, release-resolution, and engine tests for the Artificial Analysis
Intelligence and Agentic Index boards."""

import logging
from dataclasses import replace
from datetime import date

import httpx
import pytest

from backend.models.database import (
    Evaluation,
    HfArtifact,
    ModelProviderAlias,
    ModelRelease,
    ModelReleaseArtifact,
    ModelReleaseSignal,
    Paper,
    PaperTask,
)
from backend.services.leaderboard_sync import artificial_analysis_board as aa_board
from backend.services.leaderboard_sync import artificial_analysis as aa
from backend.services.leaderboard_sync.boards import BOARD_SYNCS
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.ownership import managed_methodology_prefix
from backend.services.leaderboard_sync.engine import LiveLeaderboardSyncService
from backend.services.model_release_identity_service import (
    ModelReleaseIdentityService,
)
from backend.tests.evaluation.live_board_db import (
    DATASET_ID,
    TASK_ID,
    board_session,
    legacy_row,
)
from backend.tests.evaluation.model_evidence import add_release_evidence

INTELLIGENCE = aa.INTELLIGENCE_INDEX
AGENTIC = aa.AGENTIC_INDEX
INTELLIGENCE_DATASET = DATASET_ID
AGENTIC_DATASET = DATASET_ID + 1
AGENTIC_TASK = TASK_ID + 1
REVIEWED_PAPER = "2608.00001"
EXISTING_PAPER = "https://example.com/existing"
PREFIX = managed_methodology_prefix("Artificial Analysis")
IDENTITIES = {
    "reviewed-model": ModelIdentity(
        "reviewed-model", arxiv_id=REVIEWED_PAPER, is_open=True
    ),
}
EMPTY = aa.ArtificialAnalysisLeaderboard("5", [])


def _api_row(
    slug: str, intelligence: float | None = 42.5, agentic: float | None = 41.0
):
    evaluations = {}
    if intelligence is not None:
        evaluations["artificial_analysis_intelligence_index"] = intelligence
    if agentic is not None:
        evaluations["artificial_analysis_agentic_index"] = agentic
    return {
        "slug": slug,
        "name": slug.replace("-", " ").title(),
        "release_date": "2026-08-01",
        "evaluations": evaluations,
    }


class _Response:
    def __init__(self, payload):
        self.payload = payload
        self.headers = {"x-ratelimit-remaining": "99", "x-ratelimit-limit": "100"}

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


def _single_page_client(rows):
    class Client:
        def get(self, *args, **kwargs):
            return _Response(
                {
                    "intelligence_index_version": "5",
                    "pagination": {"has_more": False, "total_pages": 1},
                    "data": rows,
                }
            )

    return Client()


def _small_indexes(monkeypatch):
    monkeypatch.setattr(
        aa,
        "INDEXES",
        tuple(
            replace(index, min_expected_models=1, max_expected_models=10)
            for index in aa.INDEXES
        ),
    )


def test_fetches_every_api_page_and_validates_reviewed_models(monkeypatch):
    identity = aa.PaperIdentity(arxiv_id="2608.00001", is_open=True)
    monkeypatch.setattr(aa, "MODEL_PAPER_IDENTITIES", {"reviewed-model": identity})
    monkeypatch.setattr(
        aa,
        "INDEXES",
        (
            replace(INTELLIGENCE, min_expected_models=2, max_expected_models=10),
            replace(AGENTIC, min_expected_models=1, max_expected_models=10),
        ),
    )
    pages = [
        {
            "intelligence_index_version": "4.1",
            "pagination": {"has_more": True, "total_pages": 2},
            "data": [_api_row("reviewed-model")],
        },
        {
            "intelligence_index_version": "4.1",
            "pagination": {"has_more": False, "total_pages": 2},
            "data": [
                _api_row("reviewed-model"),
                _api_row("other-model", intelligence=12.3, agentic=None),
            ],
        },
    ]

    class Client:
        def get(self, url, *, headers, params):
            assert url == aa.API_ENDPOINT
            assert headers == {"x-api-key": "secret"}
            assert params["page_size"] == 200
            return _Response(pages[params["page"] - 1])

    leaderboard = aa.fetch_artificial_analysis_leaderboard(
        api_key="secret", client=Client()
    )

    assert leaderboard.index_version == "4.1"
    assert [entry.slug for entry in leaderboard.entries] == [
        "reviewed-model",
        "other-model",
    ]
    assert leaderboard.entries[0].scores == {"intelligence": 42.5, "agentic": 41.0}
    assert leaderboard.entries[1].scores == {"intelligence": 12.3}
    assert (leaderboard.quota_remaining, leaderboard.quota_limit) == ("99", "100")


@pytest.mark.parametrize(
    "changed",
    [
        {"name": "Different model"},
        {"release_date": "2026-08-02"},
        {"evaluations": {"artificial_analysis_intelligence_index": 1.0}},
    ],
)
def test_rejects_conflicting_duplicate_models(changed):
    first = _api_row("duplicate-model")

    class Client:
        def get(self, *args, **kwargs):
            return _Response(
                {
                    "intelligence_index_version": "4.1",
                    "pagination": {"has_more": False, "total_pages": 1},
                    "data": [first, {**first, **changed}],
                }
            )

    with pytest.raises(ValueError, match="conflicting model slug: duplicate-model"):
        aa.fetch_artificial_analysis_leaderboard(api_key="secret", client=Client())


def test_reviewed_model_can_have_no_agentic_score(monkeypatch):
    monkeypatch.setattr(
        aa,
        "MODEL_PAPER_IDENTITIES",
        {"reviewed-model": aa.PaperIdentity(arxiv_id="2608.00001")},
    )
    _small_indexes(monkeypatch)

    result = aa.fetch_artificial_analysis_leaderboard(
        api_key="secret",
        client=_single_page_client(
            [_api_row("reviewed-model", agentic=None), _api_row("other-model")]
        ),
    )

    assert result.entries[0].scores == {"intelligence": 42.5}


def test_fetch_reports_a_few_withdrawn_reviewed_models(monkeypatch):
    identity = aa.PaperIdentity(arxiv_id="2608.00001")
    reviewed = {f"reviewed-{index}": identity for index in range(8)}
    monkeypatch.setattr(aa, "MODEL_PAPER_IDENTITIES", reviewed)
    _small_indexes(monkeypatch)
    listed = [_api_row(f"reviewed-{index}") for index in range(6)]

    leaderboard = aa.fetch_artificial_analysis_leaderboard(
        api_key="secret", client=_single_page_client(listed)
    )
    assert leaderboard.missing_reviewed == ["reviewed-6", "reviewed-7"]

    with pytest.raises(ValueError, match="missing reviewed models"):
        aa.fetch_artificial_analysis_leaderboard(
            api_key="secret", client=_single_page_client(listed[:5])
        )


def test_fetch_counts_listed_unscored_models_and_withdrawn_index(monkeypatch):
    identity = aa.PaperIdentity(arxiv_id="2608.00001")
    reviewed = {f"reviewed-{index}": identity for index in range(8)}
    monkeypatch.setattr(aa, "MODEL_PAPER_IDENTITIES", reviewed)
    _small_indexes(monkeypatch)
    listed = [
        _api_row(f"reviewed-{index}", agentic=None)
        if index < 4
        else _api_row(f"reviewed-{index}", intelligence=None, agentic=None)
        for index in range(8)
    ]

    leaderboard = aa.fetch_artificial_analysis_leaderboard(
        api_key="secret", client=_single_page_client(listed)
    )
    assert leaderboard.missing_reviewed == []
    assert leaderboard.withdrawn_indexes == ["agentic"]
    assert len(leaderboard.entries) == 4
    assert leaderboard.unscored == [f"reviewed-{index}" for index in range(4, 8)]


def test_fetch_indexes_omits_a_withdrawn_index_and_logs_the_quota(monkeypatch, caplog):
    monkeypatch.setenv("ARTIFICIAL_ANALYSIS_API_KEY", "secret")
    monkeypatch.setattr(
        aa,
        "MODEL_PAPER_IDENTITIES",
        {"reviewed-model": aa.PaperIdentity(arxiv_id=REVIEWED_PAPER)},
    )
    _small_indexes(monkeypatch)
    payload = {
        "intelligence_index_version": "5",
        "pagination": {"has_more": False, "total_pages": 1},
        "data": [
            _api_row("reviewed-model", agentic=None),
            _api_row("other-model", agentic=None),
            _api_row("listed-model", intelligence=None, agentic=None),
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-api-key"] == "secret"
        return httpx.Response(
            200,
            json=payload,
            headers={"x-ratelimit-remaining": "99", "x-ratelimit-limit": "100"},
        )

    caplog.set_level(logging.INFO, logger="cron.sync_artificial_analysis")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        published = aa_board.fetch_indexes(client)

    assert [board.dataset_slug for board, _ in published] == [INTELLIGENCE.dataset_slug]
    entries = published[0][1]
    assert [(entry.key, entry.value) for entry in entries] == [
        ("reviewed-model", 42.5),
        ("other-model", 42.5),
    ]
    assert entries[0].detail == "Intelligence Index 5: score 42.5"
    assert entries[0].source_url == f"{aa.SOURCE_URL_PREFIX}reviewed-model"
    assert "artificial_analysis_api_quota remaining=99 limit=100" in caplog.text
    assert "artificial_analysis_withdrawn_indexes agentic (rows kept)" in caplog.text


def test_job_publishes_index_tts_and_decision_feeds():
    sync = BOARD_SYNCS["sync_artificial_analysis"]

    assert sync.feeds[0] is aa_board.fetch_indexes
    assert [board.dataset_slug for board in sync.boards] == [
        INTELLIGENCE.dataset_slug,
        AGENTIC.dataset_slug,
        "artificial-analysis-provider-voice-tts-arena",
        "artificial-analysis-decision-index",
    ]
    assert set(aa_board.IDENTITIES) == set(aa.MODEL_PAPER_IDENTITIES)


def _session(papers: dict[int, str] | None = None):
    boards = tuple(aa_board.index_board(index, EMPTY) for index in aa.INDEXES)
    return board_session(boards, papers or {1000: REVIEWED_PAPER, 1001: EXISTING_PAPER})


def _leaderboard(*entries, version="5", unscored=()):
    return aa.ArtificialAnalysisLeaderboard(
        version,
        [
            aa.ArtificialAnalysisEntry(slug, name, scores, date(2026, 8, 1))
            for slug, name, scores in entries
        ],
        unscored=list(unscored),
    )


REVIEWED = ("reviewed-model", "Reviewed Model (high)", {"intelligence": 42.5})


def _sync(session, leaderboard, index=INTELLIGENCE, identities=IDENTITIES):
    board = replace(aa_board.index_board(index, leaderboard), identities=identities)
    entries = aa_board.leaderboard_entries(index, leaderboard)
    return LiveLeaderboardSyncService(session, board).sync(entries)


def _legacy_methodology(index=INTELLIGENCE, version="5") -> str:
    return (
        f"{PREFIX} Artificial Analysis Data API v2 {index.label} {version}; "
        "fetched 2026-10-27T00:00:00+00:00. Score is stored exactly as returned "
        "by the API."
    )


def _legacy(session, slug, paper_id, *, index=INTELLIGENCE, **fields):
    agentic = index is AGENTIC
    row = legacy_row(
        aa_board.index_board(index, EMPTY),
        paper_id,
        fields.pop("model_name", slug),
        task_id=AGENTIC_TASK if agentic else TASK_ID,
        dataset_id=AGENTIC_DATASET if agentic else INTELLIGENCE_DATASET,
        metrics={aa.METRIC_NAME: 1.0},
        source_url=f"{aa.SOURCE_URL_PREFIX}{slug}",
        **{"methodology": _legacy_methodology(index), **fields},
    )
    session.add(row)
    session.commit()
    return row


def _rows(session, dataset_id=INTELLIGENCE_DATASET) -> dict[str, Evaluation]:
    return {
        row.model_name: row
        for row in session.query(Evaluation).filter(Evaluation.dataset_id == dataset_id)
    }


def test_legacy_rows_are_revised_in_place_and_reviewed_slugs_bind():
    session = _session()
    legacy = _legacy(session, "reviewed-model", 1000, model_name="Old label")
    legacy_id = legacy.id
    leaderboard = _leaderboard(
        (
            "reviewed-model",
            "Reviewed Model (high)",
            {"intelligence": 42.5, "agentic": 39.0},
        )
    )

    first = [_sync(session, leaderboard, index) for index in aa.INDEXES]
    second = [_sync(session, leaderboard, index) for index in aa.INDEXES]

    assert [(s.created, s.renamed, s.changed) for s in first] == [(0, 1, 1), (1, 0, 0)]
    assert [(s.created, s.renamed, s.changed) for s in second] == [
        (0, 0, 0),
        (0, 0, 0),
    ]
    row = _rows(session)["Reviewed Model (high)"]
    assert (row.id, row.paper_id, row.metrics) == (
        legacy_id,
        1000,
        {aa.METRIC_NAME: 42.5},
    )
    assert "[upstream id reviewed-model]" in row.methodology
    assert "Intelligence Index 5: score 42.5" in row.methodology
    agentic = _rows(session, AGENTIC_DATASET)["Reviewed Model (high)"]
    assert (agentic.task_id, agentic.paper_id, agentic.is_open) == (
        AGENTIC_TASK,
        1000,
        True,
    )
    assert agentic.metrics == {aa.METRIC_NAME: 39.0}
    assert agentic.source_url == f"{aa.SOURCE_URL_PREFIX}reviewed-model"
    assert {tag.task_id for tag in session.query(PaperTask)} == {
        TASK_ID,
        AGENTIC_TASK,
    }


def test_reviewed_slugs_sharing_a_paper_tag_it_once():
    session = _session()
    identities = {
        slug: ModelIdentity(slug, arxiv_id=REVIEWED_PAPER)
        for slug in ("shared-model", "shared-model-full")
    }

    stats = _sync(
        session,
        _leaderboard(
            ("shared-model", "Shared", {"intelligence": 40.0}),
            ("shared-model-full", "Shared Full", {"intelligence": 45.0}),
        ),
        identities=identities,
    )

    assert stats.created == 2
    assert session.query(PaperTask).filter_by(paper_id=1000).count() == 1


def test_release_catalog_resolves_unreviewed_slugs():
    session = _session({1000: REVIEWED_PAPER, 1002: "https://qwen.ai/blog/qwen3.8"})
    release = ModelRelease(
        paper_id=1002,
        canonical_name="Qwen3.8 27B",
        publisher="Qwen",
        aliases=[],
        is_open=True,
    )
    aliased = ModelRelease(paper_id=1000, canonical_name="Mystery", aliases=[])
    session.add_all([release, aliased])
    session.flush()
    artifact = HfArtifact(
        repo_id="Qwen/Qwen3.8-27B",
        kind="model",
        url="https://huggingface.co/Qwen/Qwen3.8-27B",
    )
    session.add(artifact)
    session.flush()
    session.add_all(
        [
            ModelReleaseArtifact(
                model_release_id=release.id, hf_artifact_id=artifact.id
            ),
            ModelProviderAlias(
                model_release_id=aliased.id,
                provider="artificial-analysis",
                alias="mystery-slug",
            ),
        ]
    )
    session.commit()

    stats = _sync(
        session,
        _leaderboard(
            REVIEWED,
            ("qwen3-8-27b", "Qwen3.8 27B (Reasoning)", {"intelligence": 50.0}),
            ("mystery-slug", "Something Else", {"intelligence": 30.0}),
        ),
    )

    assert sorted(stats.auto_matched) == ["Qwen3.8 27B (Reasoning)", "Something Else"]
    rows = _rows(session)
    qwen = rows["Qwen3.8 27B (Reasoning)"]
    assert (qwen.paper_id, qwen.is_open) == (1002, True)
    assert rows["Something Else"].paper_id == 1000
    alias = session.query(ModelProviderAlias).filter_by(alias="qwen3-8-27b").one()
    assert (alias.provider, alias.model_release_id) == (
        "artificial-analysis",
        release.id,
    )


def test_unresolved_slug_keeps_its_rows_paper_or_stays_unreviewed():
    session = _session()
    kept = _legacy(session, "kept-model", 1001, model_name="Kept old label")
    kept_id = kept.id

    stats = _sync(
        session,
        _leaderboard(
            REVIEWED,
            ("kept-model", "Kept Model", {"intelligence": 33.0}),
            ("new-model", "New Model", {"intelligence": 31.0}),
        ),
    )

    assert stats.kept_paper == ["Kept Model"]
    assert stats.unreviewed == ["New Model"]
    rows = _rows(session)
    assert set(rows) == {"Reviewed Model (high)", "Kept Model"}
    assert (rows["Kept Model"].id, rows["Kept Model"].paper_id) == (kept_id, 1001)
    assert rows["Kept Model"].metrics == {aa.METRIC_NAME: 33.0}
    assert session.query(ModelReleaseSignal).count() == 0


def test_rows_retire_only_when_the_api_says_why():
    session = _session()
    for slug in ("absent", "unscored", "agentic-only"):
        _legacy(session, slug, 1001)
    _legacy(session, "unscored-manual", 1001, methodology="Manual")

    stats = _sync(
        session,
        _leaderboard(
            REVIEWED,
            ("agentic-only", "Agentic Only", {"agentic": 20.0}),
            unscored=["unscored", "unscored-manual"],
        ),
    )

    assert stats.deleted == ["agentic-only", "unscored"]
    assert stats.missing_upstream == ["absent"]
    assert set(_rows(session)) == {
        "Reviewed Model (high)",
        "absent",
        "unscored-manual",
    }
    assert _rows(session)["unscored-manual"].metrics == {aa.METRIC_NAME: 1.0}


def test_new_index_version_retires_unlisted_older_intelligence_rows():
    session = _session()
    _legacy(
        session, "reviewed-model", 1000, methodology=_legacy_methodology(version="4.3")
    )
    _legacy(session, "withdrawn", 1001, methodology=_legacy_methodology(version="4.3"))
    _legacy(session, "current", 1001)
    _legacy(
        session,
        "manual",
        1001,
        methodology="Manual Intelligence Index 4.3; fetched by hand",
    )
    _legacy(
        session,
        "withdrawn",
        1001,
        index=AGENTIC,
        methodology=_legacy_methodology(AGENTIC, "4.3"),
    )
    leaderboard = _leaderboard(
        ("reviewed-model", "Rescored", {"intelligence": 18.5, "agentic": 12.0})
    )

    intelligence = _sync(session, leaderboard)
    agentic = _sync(session, leaderboard, AGENTIC)

    assert intelligence.deleted == ["withdrawn"]
    assert intelligence.missing_upstream == ["current"]
    assert set(_rows(session)) == {"Rescored", "current", "manual"}
    assert "Intelligence Index 5: score 18.5" in _rows(session)["Rescored"].methodology
    assert agentic.deleted == []
    assert agentic.missing_upstream == ["withdrawn"]
    assert set(_rows(session, AGENTIC_DATASET)) == {"Rescored", "withdrawn"}


def test_engine_rows_naming_an_older_version_retire_when_unlisted():
    session = _session()
    identities = {
        **IDENTITIES,
        "dropped": ModelIdentity("dropped", source_url=EXISTING_PAPER),
    }
    _sync(
        session,
        _leaderboard(
            REVIEWED, ("dropped", "Dropped", {"intelligence": 20.0}), version="4.3"
        ),
        identities=identities,
    )
    assert "Intelligence Index 4.3: score 20" in _rows(session)["Dropped"].methodology

    stats = _sync(session, _leaderboard(REVIEWED), identities=identities)

    assert stats.deleted == ["Dropped"]
    assert set(_rows(session)) == {"Reviewed Model (high)"}


@pytest.mark.parametrize("old_slug,new_slug", aa.MODEL_SLUG_RENAMES.items())
def test_renamed_slug_revises_the_old_slugs_row_in_place(old_slug, new_slug):
    session = _session()
    old = _legacy(session, old_slug, 1001, model_name="Old label")
    old_id = old.id
    leaderboard = _leaderboard(
        REVIEWED, (new_slug, "Current label", {"intelligence": 20.6})
    )

    for run in range(2):
        stats = _sync(session, leaderboard)
        row = _rows(session)["Current label"]
        assert (row.id, row.paper_id) == (old_id, 1001)
        assert row.source_url == f"{aa.SOURCE_URL_PREFIX}{new_slug}"
        assert row.metrics == {aa.METRIC_NAME: 20.6}
        assert f"[upstream id {new_slug}]" in row.methodology
        assert stats.kept_paper == ["Current label"]
        assert (stats.created, stats.deleted) == (1 - run, [])
    assert session.query(Evaluation).count() == 2


def test_hand_written_rows_are_never_adopted():
    session = _session()
    manual = _legacy(
        session,
        "reviewed-model",
        1000,
        model_name="Hand label",
        methodology="Manual",
    )
    renamed_manual = _legacy(
        session, "k2-7b-ph2", 1001, model_name="Manual", methodology="Manual"
    )
    manual_id, renamed_manual_id = manual.id, renamed_manual.id

    stats = _sync(
        session,
        _leaderboard(
            REVIEWED, ("k2-horizon-7b", "K2 Horizon 7B", {"intelligence": 20.6})
        ),
    )

    assert (stats.created, stats.adopted, stats.unreviewed) == (
        1,
        0,
        ["K2 Horizon 7B"],
    )
    rows = _rows(session)
    assert set(rows) == {"Reviewed Model (high)", "Hand label", "Manual"}
    for row_id in (manual_id, renamed_manual_id):
        row = session.get(Evaluation, row_id)
        assert (row.methodology, row.metrics) == ("Manual", {aa.METRIC_NAME: 1.0})


def test_shared_release_identity_fails_closed_on_ambiguous_names():
    session = _session()
    for index in range(2):
        paper = Paper(
            title=f"Shared Model Report {index}",
            source="external",
            source_url=f"https://example.com/shared-{index}",
            version="v1",
            is_latest_version=True,
        )
        session.add(paper)
        session.flush()
        session.add(
            ModelRelease(
                paper_id=paper.id,
                canonical_name="Shared Model",
                publisher=f"org-{index}",
                aliases=[],
            )
        )
    session.commit()

    release = ModelReleaseIdentityService(session).resolve(
        "artificial-analysis", "shared-model", name="Shared Model"
    )

    assert release is None
    assert session.query(ModelProviderAlias).count() == 0


def _paper(session, title: str, *, source: str = "external", evidence: bool = True):
    count = session.query(Paper).count()
    identity = (
        {"arxiv_id": f"2609.{count:05d}"}
        if source == "arxiv"
        else {"source_url": f"https://example.com/release-{count}"}
    )
    paper = Paper(
        title=title, source=source, version="v1", is_latest_version=True, **identity
    )
    session.add(paper)
    session.flush()
    if evidence:
        add_release_evidence(session, paper.id)
    return paper


def test_release_name_matches_slug_spelled_with_dashes():
    session = _session({})
    paper = _paper(session, "Gemini 4 Carbon: our next frontier model")
    session.add(
        ModelRelease(paper_id=paper.id, canonical_name="Gemini 4 Carbon", aliases=[])
    )
    session.commit()

    release = ModelReleaseIdentityService(session).resolve(
        "artificial-analysis", "gemini-4-carbon", name="Gemini 4 Carbon (High)"
    )

    assert release is not None and release.paper_id == paper.id


def test_resolve_releases_binds_base_slugs_to_launch_pages():
    session = _session({})
    opus = _paper(session, "Introducing Claude Opus 5.5")
    argon = _paper(session, "Gemini 4 Argon: our next era of frontier intelligence")
    _paper(session, "A team of Gemini 4 Argon agents beats Minecraft", source="arxiv")
    _paper(session, "Introducing Twin Model")
    _paper(session, "Twin Model", source="arxiv")
    fable = _paper(session, "Introducing Claude Fable 5.2 and Claude Mythos 5.2")
    sol_luna = _paper(session, "Introducing GPT-6 Sol and Luna")
    _paper(session, "Introducing Ghost Model", evidence=False)
    session.commit()
    leaderboard = _leaderboard(
        *[
            (slug, name, {"intelligence": 50.0})
            for slug, name in [
                ("claude-opus-5-5", "Claude Opus 5.5 (Max, Default Fallback)"),
                ("claude-opus-5-5-xhigh", "Claude Opus 5.5 (Xhigh, Default Fallback)"),
                ("gemini-4-argon", "Gemini 4 Argon (High)"),
                ("twin-model", "Twin Model"),
                ("claude-fable-5-2", "Claude Fable 5.2 (Max, Default Fallback)"),
                ("claude-mythos-5-2", "Claude Mythos 5.2 (Max)"),
                ("gpt-6-luna", "GPT-6 Luna (Max)"),
                ("ghost-model", "Ghost Model"),
                ("unknown-model", "Unknown Model"),
            ]
        ]
    )
    entries = aa_board.leaderboard_entries(INTELLIGENCE, leaderboard)

    result = aa_board.resolve_releases(session, entries)

    expected = {
        "claude-opus-5-5": opus.id,
        "gemini-4-argon": argon.id,
        "claude-fable-5-2": fable.id,
        "claude-mythos-5-2": fable.id,
        "gpt-6-luna": sol_luna.id,
    }
    assert {slug: match.paper_id for slug, match in result.items()} == expected
    assert result["claude-opus-5-5"].model_name == "Claude Opus 5.5"
    aliases = {
        alias.alias: alias.model_release_id
        for alias in session.query(ModelProviderAlias).all()
    }
    assert set(aliases) == set(expected)

    again = aa_board.resolve_releases(session, entries)
    assert {slug: match.paper_id for slug, match in again.items()} == expected
    assert session.query(ModelProviderAlias).count() == len(expected)
