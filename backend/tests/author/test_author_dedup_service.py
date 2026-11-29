"""Evidence rules, HF veto and merge writes for duplicate author rows."""

import os
from collections import Counter

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.database.connection import db_manager
from backend.models.database import Author, AuthorAlias, Paper, PaperAuthor
from backend.services.author_dedup_service import (
    MAX_PAPER_AUTHORS,
    AuthorRow,
    DedupInputs,
    HfBudgetExhausted,
    HfPaperAuthors,
    Merge,
    MergeConflict,
    NameFrequency,
    apply_merge,
    claimed_by_other_account,
    load_inputs,
    plan_checked_merges,
    plan_merges,
)

FILLER = [AuthorRow(1000 + i, f"Filler{i} Person{i}", False) for i in range(600)]


def inputs(authors, papers, *, paper_authors=None, **kwargs):
    links = paper_authors or {}
    for author_id, paper_ids in papers.items():
        for paper_id in paper_ids:
            links.setdefault(paper_id, set()).add(author_id)
    return DedupInputs(
        authors=authors + FILLER,
        papers=papers,
        paper_authors=links,
        **kwargs,
    )


def planned(data):
    stats = Counter()
    merges = plan_merges(data, stats)
    return {(m.source.id, m.target.id, m.evidence) for m in merges}, stats


def test_distinctive_name_merges_into_the_only_hf_account():
    merges, _ = planned(
        inputs(
            [
                AuthorRow(1, "Ashish Vaswani", True, "essentialite"),
                AuthorRow(2, "Ashish  Vaswani", False),
            ],
            {1: {10, 11}, 2: {20}},
        )
    )
    assert merges == {(2, 1, ("distinctive_name",))}


def test_names_shared_by_two_hf_accounts_are_left_alone():
    merges, stats = planned(
        inputs(
            [
                AuthorRow(1, "Rare Name", True, "a"),
                AuthorRow(2, "Rare Name", True, "b"),
                AuthorRow(3, "Rare Name", False),
            ],
            {1: {10}, 2: {11}, 3: {12}},
        )
    )
    assert merges == set()
    assert stats["skip_shared_by_hf_accounts"] == 1


def test_common_names_need_coauthor_or_repository_evidence():
    common = [AuthorRow(500 + i, f"Wei Other{i}", False) for i in range(50)]
    common += [AuthorRow(600 + i, f"Name{i} Zhang", False) for i in range(50)]
    rows = [AuthorRow(1, "Wei Zhang", True, "weiz"), AuthorRow(2, "Wei Zhang", False)]
    coauthors = [
        AuthorRow(7, "Quillon Abernathy", False),
        AuthorRow(8, "Ysolde Marchetti", False),
    ]
    without = inputs(rows + common + coauthors, {1: {10}, 2: {20}})
    assert planned(without)[0] == set()

    with_coauthors = inputs(
        rows + common + coauthors,
        {1: {10}, 2: {20}, 7: {10, 20}, 8: {10, 20}},
        claimed={1: {10}},
    )
    assert planned(with_coauthors)[0] == {(2, 1, ("shared_coauthors",))}

    with_repository = inputs(
        rows + common, {1: {10}, 2: {20}}, repositories={10: {5}, 20: {5}}
    )
    assert planned(with_repository)[0] == {(2, 1, ("official_repository",))}


def test_coauthors_on_huge_papers_are_not_evidence():
    common = [AuthorRow(500 + i, f"Wei Other{i}", False) for i in range(50)]
    common += [AuthorRow(600 + i, f"Name{i} Zhang", False) for i in range(50)]
    rows = [AuthorRow(1, "Wei Zhang", True, "weiz"), AuthorRow(2, "Wei Zhang", False)]
    crowd = [
        AuthorRow(3000 + i, f"Crowd{i} Member{i}", False)
        for i in range(MAX_PAPER_AUTHORS + 1)
    ]
    papers = {1: {10}, 2: {20}, **{row.id: {10, 20} for row in crowd}}
    assert planned(inputs(rows + common + crowd, papers))[0] == set()


def test_two_rows_on_one_paper_at_different_positions_are_two_people():
    rows = [AuthorRow(1, "Rare Name", True, "rare"), AuthorRow(2, "Rare Name", False)]
    data = inputs(rows, {1: {10}, 2: {10}}, order={(1, 10): 1, (2, 10): 4})
    merges, stats = planned(data)
    assert merges == set()
    assert stats["skip_two_people_on_one_paper"] == 1
    data.order[(2, 10)] = 1
    assert planned(data)[0] == {(2, 1, ("same_papers",))}


def test_two_sources_on_one_paper_at_different_positions_merge_only_once():
    rows = [
        AuthorRow(1, "Rare Name", True, "rare"),
        AuthorRow(2, "Rare Name", False),
        AuthorRow(3, "Rare Name", False),
    ]
    data = inputs(rows, {1: {10}, 2: {20}, 3: {20}}, order={(2, 20): 1, (3, 20): 5})
    merges, stats = planned(data)
    assert merges == {(2, 1, ("distinctive_name",))}
    assert stats["skip_two_people_on_one_paper"] == 1


def test_attached_and_name_only_targets():
    rows = [AuthorRow(1, "Rare Name", False), AuthorRow(2, "Rare Name", False)]
    data = inputs(rows, {1: {10, 11}, 2: {20}}, attached={2})
    assert planned(data)[0] == set()
    data.attached = set()
    assert planned(data)[0] == {(2, 1, ("distinctive_name",))}


def test_name_frequency_expected_namesakes():
    frequency = NameFrequency(["Wei Zhang", "Wei Li", "Ming Zhang", "Ashish Vaswani"])
    assert frequency.expected_namesakes("wei zhang") == 2 * 2 / 4
    assert frequency.expected_namesakes("single") == 1.0


def hf_client(payloads, calls):
    def handler(request):
        arxiv_id = request.url.path.rsplit("/", 1)[-1]
        calls.append(arxiv_id)
        if arxiv_id not in payloads:
            return httpx.Response(404)
        return httpx.Response(200, json={"authors": payloads[arxiv_id]})

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_hf_claim_by_another_account_vetoes_the_merge():
    merge = Merge(
        AuthorRow(2, "Rare Name", False), AuthorRow(1, "Rare Name", True, "Rare"), ()
    )
    calls = []
    payloads = {
        "2601.00001": [{"name": "Rare Name", "user": {"user": "rare"}}],
        "2601.00002": [{"name": "Rare  name", "user": {"user": "someone-else"}}],
        "2601.00003": [{"name": "Rare Name"}],
    }
    hf = HfPaperAuthors(hf_client(payloads, calls), sleep=lambda _s: None)
    assert not claimed_by_other_account(
        merge, {"2601.00001", "2601.00003", "2699.9"}, hf
    )
    assert claimed_by_other_account(merge, {"2601.00002"}, hf)
    claimed_by_other_account(merge, {"2601.00001"}, hf)
    assert calls.count("2601.00001") == 1

    limited = HfPaperAuthors(
        hf_client(payloads, []), max_requests=1, sleep=lambda _s: None
    )
    limited.authors("2601.00001")
    with pytest.raises(HfBudgetExhausted):
        limited.authors("2601.00002")


def test_a_vetoed_source_does_not_block_its_namesake_on_the_same_paper():
    rows = [
        AuthorRow(1, "Rare Name", True, "rare"),
        AuthorRow(2, "Rare Name", False),
        AuthorRow(3, "Rare Name", False),
    ]
    data = inputs(rows, {1: {10}, 2: {20}, 3: {20}}, order={(2, 20): 1, (3, 20): 5})
    payloads = {
        "2601.00002": [{"name": "Rare Name", "user": {"user": "someone-else"}}],
        "2601.00003": [{"name": "Rare Name"}],
    }
    hf = HfPaperAuthors(hf_client(payloads, []), sleep=lambda _s: None)
    papers = {2: {"2601.00002"}, 3: {"2601.00003"}}
    merges, stats = plan_checked_merges(data, papers.__getitem__, hf, limit=10)
    assert [(m.source.id, m.target.id) for m in merges] == [(3, 1)]
    assert data.vetoed == {2}
    assert stats["vetoed_claimed_by_other_account"] == 1


def test_hf_budget_defers_the_remaining_merges():
    rows = [AuthorRow(1, "Rare Name", True, "rare")] + [
        AuthorRow(i, "Rare Name", False) for i in (2, 3)
    ]
    data = inputs(rows, {1: {10}, 2: {20}, 3: {30}})
    hf = HfPaperAuthors(hf_client({}, []), max_requests=1, sleep=lambda _s: None)
    papers = {2: {"2601.00002"}, 3: {"2601.00003"}}
    merges, stats = plan_checked_merges(data, papers.__getitem__, hf, limit=10)
    assert [m.source.id for m in merges] == [2]
    assert stats["deferred_hf_budget"] == 1


@pytest.fixture
def db():
    if os.environ.get("PWC_TEST_DATABASE") != "1":
        pytest.skip("Requires explicit disposable PostgreSQL database")
    assert "test" in db_manager.settings.db_name
    with db_manager.engine.connect() as connection:
        transaction = connection.begin()
        with Session(
            bind=connection, join_transaction_mode="create_savepoint"
        ) as session:
            yield session
        transaction.rollback()


def test_apply_merge_moves_links_aliases_and_deletes_the_source(db):
    target = Author(name="Rare Dedup Name", hf_username="rare-dedup")
    source = Author(name="Rare Dedup Name")
    older = Author(name="Rare Dedup Older")
    db.add_all([target, source, older])
    db.flush()
    shared = Paper(
        title="Shared",
        abstract="",
        arxiv_id="2699.00001",
        version="v1",
        is_latest_version=True,
    )
    own = Paper(
        title="Own",
        abstract="",
        arxiv_id="2699.00002",
        version="v1",
        is_latest_version=True,
    )
    db.add_all([shared, own])
    db.flush()
    db.add_all(
        [
            PaperAuthor(paper_id=shared.id, author_id=target.id, author_order=2),
            PaperAuthor(paper_id=shared.id, author_id=source.id, author_order=2),
            PaperAuthor(paper_id=own.id, author_id=source.id, author_order=3),
            AuthorAlias(alias_id=older.id + 100000, author_id=source.id),
        ]
    )
    db.flush()

    data = load_inputs(db)
    assert data.papers[source.id] == {shared.id, own.id}
    assert data.order[(source.id, own.id)] == 3
    assert data.paper_authors[shared.id] == {source.id, target.id}
    rows = {row.id: row for row in data.authors}
    assert rows[target.id].hf_linked and not rows[source.id].hf_linked

    change = apply_merge(
        db, Merge(rows[source.id], rows[target.id], ("distinctive_name",))
    )
    assert (change["links_moved"], change["duplicate_links_removed"]) == (1, 1)
    assert len(change["former_links"]) == 2
    source_id, target_id, alias_id = source.id, target.id, older.id + 100000
    shared_id, own_id = shared.id, own.id
    db.expire_all()
    assert db.get(Author, source_id) is None
    links = db.execute(
        text(
            "SELECT paper_id, author_order FROM paper_authors WHERE author_id = :t ORDER BY paper_id"
        ),
        {"t": target_id},
    ).all()
    assert [tuple(row) for row in links] == [(shared_id, 2), (own_id, 3)]
    aliases = (
        db.execute(
            text(
                "SELECT alias_id FROM author_aliases WHERE author_id = :t ORDER BY alias_id"
            ),
            {"t": target_id},
        )
        .scalars()
        .all()
    )
    assert aliases == sorted([source_id, alias_id])


def test_apply_merge_refuses_two_people_on_one_paper(db):
    target = Author(name="Rare Conflict Name", hf_username="rare-conflict")
    source = Author(name="Rare Conflict Name")
    db.add_all([target, source])
    db.flush()
    paper = Paper(
        title="Two namesakes",
        abstract="",
        arxiv_id="2699.00003",
        version="v1",
        is_latest_version=True,
    )
    db.add(paper)
    db.flush()
    db.add_all(
        [
            PaperAuthor(paper_id=paper.id, author_id=target.id, author_order=1),
            PaperAuthor(paper_id=paper.id, author_id=source.id, author_order=4),
        ]
    )
    db.flush()
    merge = Merge(
        AuthorRow(source.id, source.name, False),
        AuthorRow(target.id, target.name, True, "rare-conflict"),
        ("distinctive_name",),
    )
    with pytest.raises(MergeConflict):
        apply_merge(db, merge)
    assert (
        db.execute(
            text("SELECT count(*) FROM paper_authors WHERE paper_id = :p"),
            {"p": paper.id},
        ).scalar()
        == 2
    )
