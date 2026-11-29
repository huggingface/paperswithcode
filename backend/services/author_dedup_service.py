"""Merge duplicate author rows that provably name the same person.

Importers create a name-only author when a byline cannot be tied to an
existing row, so the same person can end up with several rows. This service
merges a name-only row into its namesake only on evidence:

- Names that two or more Hugging Face accounts share are left alone.
- The target is the single HF-linked row, else the name-only row with most papers.
- A source row needs one of: an official repository shared with the target's
  papers, at least ``MIN_SHARED_COAUTHORS`` distinctive coauthors in common
  with the target's claimed papers (papers with more than
  ``MAX_PAPER_AUTHORS`` authors do not count), or a distinctive name
  (fewer than ``MAX_EXPECTED_NAMESAKES`` expected namesakes) on at most
  ``MAX_SOURCE_PAPERS`` papers.
- Rows with a Scholar profile or candidate, photo, follow or HF link are never
  sources, and two rows on one paper at different byline positions are two
  people.
- A merge is vetoed when Hugging Face shows the source's paper claimed by a
  different account.

A merged row is deleted and aliased to its target, so ``/authors/<old id>``
keeps resolving.
"""

from __future__ import annotations

import re
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

import httpx
from sqlalchemy import text
from sqlalchemy.orm import Session

MAX_EXPECTED_NAMESAKES = 0.02
MAX_SOURCE_PAPERS = 5
MIN_SHARED_COAUTHORS = 2
MAX_PAPER_AUTHORS = 100
HF_PAPER_URL = "https://huggingface.co/api/papers/{arxiv_id}"
USER_AGENT = "PapersWithCode-AuthorDedup/1.0 (https://paperswithcode.co)"


def name_key(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip()).lower()


@dataclass(frozen=True)
class AuthorRow:
    id: int
    name: str
    hf_linked: bool
    hf_username: str | None = None


@dataclass
class DedupInputs:
    authors: list[AuthorRow]
    papers: dict[int, set[int]] = field(default_factory=dict)
    claimed: dict[int, set[int]] = field(default_factory=dict)
    order: dict[tuple[int, int], int | None] = field(default_factory=dict)
    paper_authors: dict[int, set[int]] = field(default_factory=dict)
    repositories: dict[int, set[int]] = field(default_factory=dict)
    attached: set[int] = field(default_factory=set)
    vetoed: set[int] = field(default_factory=set)


@dataclass(frozen=True)
class Merge:
    source: AuthorRow
    target: AuthorRow
    evidence: tuple[str, ...]


class NameFrequency:
    def __init__(self, names: Iterable[str]):
        self.first: Counter[str] = Counter()
        self.last: Counter[str] = Counter()
        self.total = 0
        for name in names:
            self.total += 1
            tokens = name_key(name).split()
            if len(tokens) >= 2:
                self.first[tokens[0]] += 1
                self.last[tokens[-1]] += 1

    def expected_namesakes(self, key: str) -> float:
        tokens = key.split()
        if len(tokens) < 2 or not self.total:
            return 1.0
        return self.first[tokens[0]] * self.last[tokens[-1]] / self.total


def duplicate_groups(authors: Iterable[AuthorRow]) -> dict[str, list[AuthorRow]]:
    groups: dict[str, list[AuthorRow]] = defaultdict(list)
    for author in authors:
        groups[name_key(author.name)].append(author)
    return {key: rows for key, rows in groups.items() if len(rows) > 1}


def plan_merges(inputs: DedupInputs, stats: Counter[str] | None = None) -> list[Merge]:
    stats = stats if stats is not None else Counter()
    frequency = NameFrequency(author.name for author in inputs.authors)
    names = {author.id: name_key(author.name) for author in inputs.authors}
    papers = defaultdict(set, inputs.papers)
    coauthors = defaultdict(set, inputs.paper_authors)
    repositories = defaultdict(set, inputs.repositories)
    merges = []
    for key, rows in sorted(duplicate_groups(inputs.authors).items()):
        linked = [row for row in rows if row.hf_linked]
        if len(linked) >= 2:
            stats["skip_shared_by_hf_accounts"] += 1
            continue
        target = (
            linked[0] if linked else max(rows, key=lambda r: (len(papers[r.id]), -r.id))
        )
        anchors = inputs.claimed.get(target.id) or papers[target.id]
        target_coauthors = {
            coauthor
            for paper in anchors
            if len(coauthors[paper]) <= MAX_PAPER_AUTHORS
            for coauthor in coauthors[paper]
            if names.get(coauthor) != key
            and frequency.expected_namesakes(names.get(coauthor, ""))
            < MAX_EXPECTED_NAMESAKES
        }
        target_repositories = {
            repo for paper in anchors for repo in repositories[paper]
        }
        expected = frequency.expected_namesakes(key)
        positions = {
            paper: inputs.order.get((target.id, paper)) for paper in papers[target.id]
        }
        for source in rows:
            if source is target:
                continue
            source_papers = papers[source.id]
            if source.id in inputs.vetoed:
                stats["skip_vetoed"] += 1
                continue
            if source.hf_linked or source.id in inputs.attached:
                stats["skip_attached"] += 1
                continue
            if not source_papers:
                stats["skip_no_papers"] += 1
                continue
            if any(
                paper in positions
                and positions[paper] != inputs.order.get((source.id, paper))
                for paper in source_papers
            ):
                stats["skip_two_people_on_one_paper"] += 1
                continue
            shared_papers = source_papers & papers[target.id]
            evidence = evidence_for(
                source_papers,
                shared_papers,
                target_repositories,
                target_coauthors,
                repositories,
                coauthors,
                expected,
            )
            if not evidence:
                stats["skip_no_evidence"] += 1
                continue
            stats["planned"] += 1
            merges.append(Merge(source, target, evidence))
            for paper in source_papers:
                positions[paper] = inputs.order.get((source.id, paper))
    return merges


def evidence_for(
    source_papers: set[int],
    shared_papers: set[int],
    target_repositories: set[int],
    target_coauthors: set[int],
    repositories: dict[int, set[int]],
    coauthors: dict[int, set[int]],
    expected: float,
) -> tuple[str, ...]:
    if source_papers <= shared_papers:
        return ("same_papers",)
    evidence = []
    if {
        repo for paper in source_papers for repo in repositories[paper]
    } & target_repositories:
        evidence.append("official_repository")
    shared = {
        coauthor
        for paper in source_papers
        if len(coauthors[paper]) <= MAX_PAPER_AUTHORS
        for coauthor in coauthors[paper]
    } & target_coauthors
    if len(shared) >= MIN_SHARED_COAUTHORS:
        evidence.append("shared_coauthors")
    if expected < MAX_EXPECTED_NAMESAKES and len(source_papers) <= MAX_SOURCE_PAPERS:
        evidence.append("distinctive_name")
    return tuple(evidence)


ATTACHED_SQL = text(
    """
    SELECT author_id FROM author_google_scholar_profiles WHERE author_id = ANY(:ids)
    UNION SELECT author_id FROM author_google_scholar_candidates WHERE author_id = ANY(:ids)
    UNION SELECT author_id FROM author_photos WHERE author_id = ANY(:ids)
    UNION SELECT entity_id FROM research_follows
          WHERE kind = 'author' AND entity_id = ANY(:ids)
    """
)


def load_inputs(db: Session) -> DedupInputs:
    authors = [
        AuthorRow(row.id, row.name, row.hf_linked, row.hf_username)
        for row in db.execute(
            text(
                "SELECT id, name, hf_username, "
                "(hf_id IS NOT NULL OR hf_username IS NOT NULL) AS hf_linked "
                "FROM authors"
            )
        )
    ]
    inputs = DedupInputs(authors=authors)
    group_ids = [row.id for rows in duplicate_groups(authors).values() for row in rows]
    if not group_ids:
        return inputs
    for author_id, paper_id, claimed, author_order in db.execute(
        text(
            "SELECT author_id, paper_id, claimed, author_order FROM paper_authors "
            "WHERE author_id = ANY(:ids)"
        ),
        {"ids": group_ids},
    ):
        inputs.papers.setdefault(author_id, set()).add(paper_id)
        inputs.order[(author_id, paper_id)] = author_order
        if claimed:
            inputs.claimed.setdefault(author_id, set()).add(paper_id)
    paper_ids = sorted({paper for papers in inputs.papers.values() for paper in papers})
    for paper_id, author_id in db.execute(
        text(
            "SELECT paper_id, author_id FROM paper_authors WHERE paper_id = ANY(:ids)"
        ),
        {"ids": paper_ids},
    ):
        inputs.paper_authors.setdefault(paper_id, set()).add(author_id)
    for paper_id, repository_id in db.execute(
        text(
            "SELECT paper_id, repository_id FROM paper_repositories "
            "WHERE is_official AND paper_id = ANY(:ids)"
        ),
        {"ids": paper_ids},
    ):
        inputs.repositories.setdefault(paper_id, set()).add(repository_id)
    inputs.attached = set(db.execute(ATTACHED_SQL, {"ids": group_ids}).scalars())
    return inputs


class HfPaperAuthors:
    """Fetch HF author lists for arXiv papers, paced and bounded per run."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        max_requests: int = 1000,
        delay_seconds: float = 0.5,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.client = client or httpx.Client(
            headers={"User-Agent": USER_AGENT}, timeout=20
        )
        self.remaining = max_requests
        self.delay_seconds = delay_seconds
        self.sleep = sleep
        self.cache: dict[str, list[dict] | None] = {}

    def authors(self, arxiv_id: str) -> list[dict] | None:
        if arxiv_id in self.cache:
            return self.cache[arxiv_id]
        if self.remaining <= 0:
            raise HfBudgetExhausted
        self.remaining -= 1
        for attempt in range(4):
            response = self.client.get(HF_PAPER_URL.format(arxiv_id=arxiv_id))
            if response.status_code != 429:
                break
            self.sleep(30 * (attempt + 1))
        self.sleep(self.delay_seconds)
        if response.status_code == 200:
            self.cache[arxiv_id] = response.json().get("authors", [])
        elif response.status_code == 404:
            self.cache[arxiv_id] = None
        else:
            response.raise_for_status()
            self.cache[arxiv_id] = None
        return self.cache[arxiv_id]


class HfBudgetExhausted(Exception):
    """The run used its HF request budget; remaining merges wait for the next run."""


def claimed_by_other_account(
    merge: Merge, arxiv_ids: Iterable[str], hf: HfPaperAuthors
) -> bool:
    key = name_key(merge.source.name)
    target_user = (merge.target.hf_username or "").lower()
    for arxiv_id in sorted(arxiv_ids):
        for author in hf.authors(arxiv_id) or []:
            if name_key(author.get("name", "")) != key:
                continue
            user = ((author.get("user") or {}).get("user") or "").lower()
            if user and user != target_user:
                return True
    return False


def plan_checked_merges(
    inputs: DedupInputs,
    arxiv_ids: Callable[[int], Iterable[str]],
    hf: HfPaperAuthors,
    limit: int,
) -> tuple[list[Merge], Counter[str]]:
    """Plan, veto on HF claims, and replan without vetoed sources until stable.

    A vetoed source must not keep its papers' byline positions on the target,
    or a namesake it blocked could never merge.
    """
    verdicts: dict[int, bool] = {}
    while True:
        stats: Counter[str] = Counter()
        merges = plan_merges(inputs, stats)[:limit]
        accepted: list[Merge] = []
        replan = False
        for merge in merges:
            source = merge.source.id
            if source not in verdicts:
                try:
                    verdicts[source] = claimed_by_other_account(
                        merge, arxiv_ids(source), hf
                    )
                except HfBudgetExhausted:
                    stats["deferred_hf_budget"] = len(merges) - len(accepted)
                    break
            if verdicts[source]:
                inputs.vetoed.add(source)
                replan = True
                break
            accepted.append(merge)
        if not replan:
            stats["vetoed_claimed_by_other_account"] = len(inputs.vetoed)
            return accepted, stats


def arxiv_ids_by_author(db: Session, author_ids: list[int]) -> dict[int, set[str]]:
    result: dict[int, set[str]] = {author_id: set() for author_id in author_ids}
    for author_id, arxiv_id in db.execute(
        text(
            "SELECT pa.author_id, p.arxiv_id FROM paper_authors pa "
            "JOIN papers p ON p.id = pa.paper_id "
            "WHERE pa.author_id = ANY(:ids) AND p.arxiv_id IS NOT NULL"
        ),
        {"ids": author_ids},
    ):
        result[author_id].add(arxiv_id)
    return result


class MergeConflict(Exception):
    """Source and target sit on one paper at different byline positions."""


def apply_merge(db: Session, merge: Merge) -> dict:
    source, target = merge.source.id, merge.target.id
    conflicts = (
        db.execute(
            text(
                "SELECT s.paper_id FROM paper_authors s JOIN paper_authors t "
                "ON t.paper_id = s.paper_id AND t.author_id = :t "
                "WHERE s.author_id = :s AND t.author_order IS DISTINCT FROM s.author_order"
            ),
            {"s": source, "t": target},
        )
        .scalars()
        .all()
    )
    if conflicts:
        raise MergeConflict(f"authors {source} and {target} on papers {conflicts}")
    links = [
        dict(row._mapping)
        for row in db.execute(
            text("SELECT * FROM paper_authors WHERE author_id = :s"), {"s": source}
        )
    ]
    removed = db.execute(
        text(
            "DELETE FROM paper_authors s USING paper_authors t "
            "WHERE s.author_id = :s AND t.author_id = :t AND t.paper_id = s.paper_id"
        ),
        {"s": source, "t": target},
    ).rowcount
    moved = db.execute(
        text("UPDATE paper_authors SET author_id = :t WHERE author_id = :s"),
        {"s": source, "t": target},
    ).rowcount
    db.execute(
        text("UPDATE author_aliases SET author_id = :t WHERE author_id = :s"),
        {"s": source, "t": target},
    )
    db.execute(
        text("INSERT INTO author_aliases (alias_id, author_id) VALUES (:s, :t)"),
        {"s": source, "t": target},
    )
    db.execute(text("DELETE FROM authors WHERE id = :s"), {"s": source})
    return {
        "action": "merge_author",
        "author_id": source,
        "name": merge.source.name,
        "into_author_id": target,
        "evidence": list(merge.evidence),
        "links_moved": moved,
        "duplicate_links_removed": removed,
        "former_links": links,
    }
