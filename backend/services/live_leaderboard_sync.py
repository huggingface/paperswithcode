"""Shared engine for live leaderboard syncs.

A board module parses its official leaderboard into ``LeaderboardEntry`` rows
and declares a reviewed ``ModelIdentity`` map; this engine resolves papers,
hands unreviewed names to the release radar, and creates, revises, and
retires the rows it owns. It never creates papers. A managed row whose entry
leaves the upstream board is deleted, or loses only this board's metric when
it carries another. A row with reviewer notes, or on a board that trims old
models without restating them (``retire_missing=False``), is kept and reported.

A managed methodology is the sync's head followed by any reviewer notes. The
engine rewrites the head on every run and keeps the notes; adopting a
hand-imported row keeps its methodology as the notes. A board migrated from a
bespoke sync names each pre-engine row's upstream key with ``legacy_key``, so
the engine revises those rows in place instead of recreating them.

A board ranks by one metric and may publish secondary metrics from the same
upstream row (``extra_metrics``); the engine writes, reranks, and retires them
with the primary metric.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy.orm import Session

from backend.models.database import (
    Evaluation,
    Paper,
    PaperTask,
)
from backend.services.evaluation_service import EvaluationService
from backend.services.leaderboard_model_matching_service import (
    LeaderboardModel,
    MatchedModel,
    LeaderboardModelMatcher,
)
from backend.services.leaderboard_sync_catalog import (
    ModelIdentity,
    is_paper_backed,
    resolve_identity_papers,
    resolve_leaderboard,
    score_matches,
)
from backend.services.leaderboard_sync_ownership import managed_methodology_prefix


@dataclass(frozen=True)
class LeaderboardEntry:
    """One official leaderboard row, already on the board's metric scale."""

    name: str
    value: float | Decimal
    detail: str
    harness: str | None = None
    lab: str = ""
    source_url: str | None = None
    evaluated_on: date | None = None
    upstream_id: str | None = None
    match_name: str | None = None
    extra_metrics: dict[str, float | Decimal] = field(default_factory=dict)
    hf_model_url: str | None = None
    is_open: bool = False
    num_parameters: int | None = None

    @property
    def label(self) -> str:
        return f"{self.name} ({self.harness})" if self.harness else self.name

    @property
    def key(self) -> str:
        """The reviewed-identity key: the board's stable id, else its name."""
        return self.upstream_id or self.name

    @property
    def model(self) -> LeaderboardModel:
        """The model the catalog matcher looks up: ``match_name`` drops any
        board-specific variant from the upstream name."""
        return LeaderboardModel(self.match_name or self.name, self.lab)


@dataclass(frozen=True)
class LiveLeaderboard:
    """Static configuration of one synced board.

    Several boards may share a benchmark when each publishes its own metric
    (Physics-IQ Verified's I2V and V2V tracks): a board only reads and writes
    rows that carry its metric.

    An auto-matched entry is named after its catalog model, so the settings of
    one model share a row; ``effort_in_model_name`` keeps the upstream name
    with its effort setting instead, for boards whose reviewed names do. On a
    board keyed by upstream ids, the reviewed names are ids, so it names
    reviewed rows after the upstream entry too.

    ``extra_metrics`` names the secondary metrics an entry may carry; rows are
    selected, deduplicated, and ranked by ``metric`` alone, which
    ``lower_is_better`` marks as an error rate.

    An auto-matched model is open when the catalog says so or the board lists
    it as open-weight (``LeaderboardEntry.is_open``).

    ``paper_backed_only`` publishes an auto-matched model only when its paper
    is on arXiv or is a technical report, and retires a managed row whose
    model now resolves to a paper that is not; reviewed identities are
    trusted.

    ``resolve`` replaces the catalog matcher for unreviewed entries: it returns
    their papers keyed by ``LeaderboardEntry.key``, and unresolved entries are
    reported as unreviewed without a release-radar signal. ``retire_row``
    retires a managed row whose entry left the board even when
    ``retire_missing`` is off, for boards whose feed says why a model went.

    ``keep_row_paper`` publishes an unreviewed entry that neither the matcher
    nor ``resolve`` places onto the paper of its existing managed row, so a
    model a board already shows does not stall when its release resolution
    changes.

    ``row_per_paper`` keeps one row per paper: the best entry among all that
    resolve to the paper publishes it, under that entry's name, and a managed
    row retires once its paper is no longer published (unless its paper is
    only missing from the catalog). Such a board's ``min_selected`` counts
    reviewed papers rather than configurations. ``yield_to_unmanaged`` skips a paper when
    a hand-imported row on it scores at least as well, deleting the managed
    row. On such boards ``legacy_prefixes`` name the methodology of rows an
    older process wrote: one is adopted when the board scores at least as
    well and otherwise kept, suppressing the entry.

    ``min_kept_fraction`` refuses a run that would publish fewer than that
    fraction of the board's managed rows, for boards whose papers are
    resolved per entry rather than from a reviewed map.

    A managed row whose entry now resolves to another paper moves with it,
    keeping its id; any other managed row left for an entry the run
    published is a stale copy and is retired.

    ``legacy_key`` reads the upstream key (``LeaderboardEntry.key``) from a
    row that a bespoke pre-engine sync wrote under the same managed prefix.
    """

    source: str
    provider: str
    url: str
    task_slug: str
    dataset_slug: str
    metric: str
    identities: dict[str, ModelIdentity]
    min_selected: int
    protocol: str = ""
    model_name_suffix: str = ""
    excluded: dict[str, str] = field(default_factory=dict)
    adopt_unmanaged: bool = True
    effort_in_model_name: bool = False
    retire_missing: bool = True
    legacy_key: Callable[[Evaluation], str | None] | None = None
    extra_metrics: tuple[str, ...] = ()
    lower_is_better: bool = False
    paper_backed_only: bool = False
    resolve: (
        Callable[[Session, list[LeaderboardEntry]], dict[str, MatchedModel]] | None
    ) = None
    retire_row: Callable[[Evaluation], bool] | None = None
    keep_row_paper: bool = False
    row_per_paper: bool = False
    yield_to_unmanaged: bool = False
    legacy_prefixes: tuple[str, ...] = ()
    min_kept_fraction: float = 0.0

    @property
    def metrics(self) -> tuple[str, ...]:
        """The primary metric followed by the secondary metrics it publishes."""
        return (self.metric, *self.extra_metrics)

    @property
    def managed_prefix(self) -> str:
        return managed_methodology_prefix(self.source)

    @property
    def managed_head(self) -> re.Pattern[str]:
        """Match a managed methodology, capturing the reviewer notes after it."""
        protocol = f" {re.escape(self.protocol)}" if self.protocol else ""
        return re.compile(
            f"{re.escape(self.managed_prefix)} Official leaderboard entry "
            rf".*?, (?:listed|reported) at \S+\.{protocol}(?: (?P<notes>.*))?$",
            re.DOTALL,
        )

    @property
    def managed_label(self) -> re.Pattern[str]:
        """Match a managed methodology, capturing the upstream entry label and,
        for a board with stable ids, the entry's upstream id."""
        return re.compile(
            f"{re.escape(self.managed_prefix)} Official leaderboard entry "
            r'"(?P<label>.*?)"(?: \[upstream id (?P<upstream_id>[^\]]+)\])?: '
        )


@dataclass
class LiveSyncStats:
    fetched: int = 0
    excluded: int = 0
    matched: int = 0
    created: int = 0
    changed: int = 0
    adopted: int = 0
    renamed: int = 0
    auto_matched: list[str] = field(default_factory=list)
    unreviewed: list[str] = field(default_factory=list)
    missing_papers: list[str] = field(default_factory=list)
    not_paper_backed: list[str] = field(default_factory=list)
    suppressed: list[str] = field(default_factory=list)
    moved: list[str] = field(default_factory=list)
    kept_paper: list[str] = field(default_factory=list)
    missing_upstream: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


_BARE_KEY = re.compile(r"([{,])\s*([A-Za-z_$][\w$]*)\s*:")
_SINGLE_QUOTED = re.compile(r"'((?:[^'\\]|\\.)*)'")
_BARE_DECIMAL = re.compile(r"(?<![\w.])(-?)\.(\d)")
_LINE_COMMENT = re.compile(r"(?m)^\s*//.*$")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_TRAILING_COMMA = re.compile(r",(\s*[}\]])")


def js_literal(source: str, start: int, what: str) -> Any:
    """Decode the plain-data JS object or array literal that begins at ``start``.

    Handles the minifier and hand-written forms these sites use: bare and
    single-quoted keys, single-quoted strings, ``.5`` numbers, comments, and
    trailing commas. Anything else (calls, identifiers) fails loudly.
    """
    if source[start : start + 1] not in ("{", "["):
        raise ValueError(f"{what} does not start with an object or array")
    depth = 0
    quote = ""
    escaped = False
    for index in range(start, len(source)):
        char = source[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
            if depth == 0:
                literal = source[start : index + 1]
                break
    else:
        raise ValueError(f"{what} literal is unterminated")
    literal = _BLOCK_COMMENT.sub("", _LINE_COMMENT.sub("", literal))
    literal = _SINGLE_QUOTED.sub(
        lambda match: json.dumps(match[1].replace("\\'", "'")), literal
    )
    literal = _BARE_DECIMAL.sub(r"\g<1>0.\2", _BARE_KEY.sub(r'\1"\2":', literal))
    try:
        return json.loads(_TRAILING_COMMA.sub(r"\1", literal))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{what} literal is not plain data") from exc


USER_AGENT = (
    "Mozilla/5.0 (compatible; PapersWithCodeLeaderboardSync/1.0; "
    "+https://paperswithcode.co)"
)


def fetch_text(
    url: str, client: httpx.Client | None = None, *, user_agent: str = USER_AGENT
) -> str:
    owned_client = client is None
    active_client = client or httpx.Client(
        timeout=httpx.Timeout(30, connect=5), follow_redirects=True
    )
    try:
        response = active_client.get(url, headers={"User-Agent": user_agent})
        response.raise_for_status()
        return response.text
    finally:
        if owned_client:
            active_client.close()


def _published_value(stored: Any, value: float | Decimal) -> Any:
    """Keep a stored value that rounds to the listed one, else take the listing."""
    listed = value if isinstance(value, Decimal) else Decimal(str(value))
    return stored if score_matches(stored, listed) else float(value)


def _number(value: Any) -> float | None:
    """A stored metric value as a float; hand-imported rows may hold strings."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _model_name(entry: LeaderboardEntry) -> str:
    return entry.model.name


def _entry_key(entry: LeaderboardEntry) -> str:
    return entry.key


def check_entry_count(entries: list, what: str, low: int, high: int) -> None:
    if not low <= len(entries) <= high:
        raise ValueError(f"{what} has {len(entries)} entries; expected {low}-{high}")


class LiveLeaderboardSyncService:
    """Create, revise, and retire one board's managed rows; never create papers."""

    def __init__(self, db: Session, board: LiveLeaderboard):
        self.db = db
        self.board = board

    def _methodology(self, entry: LeaderboardEntry, notes: str) -> str:
        board = self.board
        upstream_id = f" [upstream id {entry.upstream_id}]" if entry.upstream_id else ""
        parts = [
            f"{board.managed_prefix} Official leaderboard entry "
            f'"{entry.label}"{upstream_id}: {entry.detail}, listed at {board.url}.',
            board.protocol,
            notes,
        ]
        return " ".join(part for part in parts if part)

    def _better(self, value: Any, other: Any, *, ties: bool = False) -> bool:
        """Whether ``value`` beats ``other`` on the board's metric; a missing
        or non-numeric ``other`` always loses, and ``ties`` counts a tie."""
        value, other = _number(value), _number(other)
        if other is None:
            return True
        if value is None:
            return False
        if value == other:
            return ties
        return value < other if self.board.lower_is_better else value > other

    def _managed_notes(self, row: Evaluation) -> str:
        """Return the reviewer notes kept beneath a managed row's head."""
        head = self.board.managed_head.match((row.methodology or "").strip())
        return (head and head.group("notes")) or ""

    def _row_label(self, row: Evaluation, labels_by_key: dict[str, str]) -> str | None:
        """Return the upstream label a managed row publishes, or None if unmanaged.

        A row that records an upstream id, or a pre-engine row's key, maps to
        that entry's current label, so a renamed entry keeps its row. A key
        that left the board stays bare, which is not an upstream label, so the
        row retires like any other managed row.
        """
        board = self.board
        methodology = row.methodology or ""
        if label := board.managed_label.match(methodology):
            if upstream_id := label["upstream_id"]:
                return labels_by_key.get(upstream_id, upstream_id)
            return label["label"]
        if board.legacy_key is None or not methodology.startswith(board.managed_prefix):
            return None
        if (key := board.legacy_key(row)) is None:
            return None
        return labels_by_key.get(key, key)

    def sync(
        self,
        entries: list[LeaderboardEntry],
        *,
        commit: bool = True,
    ) -> LiveSyncStats:
        board = self.board
        for entry in entries:
            if unknown := set(entry.extra_metrics) - set(board.extra_metrics):
                raise ValueError(
                    f"{board.source} entry {entry.label!r} carries undeclared "
                    f"metrics {sorted(unknown)!r}"
                )
        fetched = len(entries)
        upstream_labels = {e.label for e in entries}
        labels_by_key = {e.key: e.label for e in entries}
        entries = [e for e in entries if e.key not in board.excluded]
        reviewed = [e for e in entries if e.key in board.identities]
        reviewed_models = {
            (
                board.identities[e.key].paper_key,
                None if board.row_per_paper else board.identities[e.key].model_name,
                e.harness,
            )
            for e in reviewed
        }
        if len(reviewed_models) < board.min_selected:
            raise RuntimeError(
                f"{board.source} has only {len(reviewed_models)} reviewed models; "
                "refusing to update the managed leaderboard"
            )
        stats = LiveSyncStats(fetched=fetched, excluded=fetched - len(entries))
        try:
            task, dataset = resolve_leaderboard(
                self.db,
                board.source,
                board.task_slug,
                board.dataset_slug,
                board.metrics,
            )
            paper_ids = resolve_identity_papers(self.db, board.identities.values())
            new_entries = [e for e in entries if e.key not in board.identities]
            matcher = LeaderboardModelMatcher(
                self.db,
                provider=board.provider,
                leaderboard_name=board.source,
                leaderboard_url=board.url,
            )
            if board.resolve is None:
                matched = matcher.match([e.model for e in new_entries])
                match_key = _model_name
            else:
                matched = board.resolve(self.db, new_entries)
                match_key = _entry_key
            rows = [
                row
                for row in self.db.query(Evaluation)
                .filter(
                    Evaluation.task_id == task.id,
                    Evaluation.dataset_id == dataset.id,
                )
                .order_by(Evaluation.id)
                .all()
                if board.metric in (row.metrics or {})
            ]
            rows_by_identity: dict[tuple[int, str, str | None], Evaluation] = {}
            unmanaged_by_model: dict[tuple[int, str], Evaluation] = {}
            managed_by_label: dict[tuple[int, str], Evaluation] = {}
            for row in rows:
                rows_by_identity.setdefault(
                    (row.paper_id, row.model_name, row.harness), row
                )
                if label := self._row_label(row, labels_by_key):
                    managed_by_label.setdefault((row.paper_id, label), row)
                elif not (row.methodology or "").startswith(board.managed_prefix):
                    unmanaged_by_model.setdefault((row.paper_id, row.model_name), row)
            managed_rows_by_label: dict[str, Evaluation] = {}
            for (_, label), row in managed_by_label.items():
                managed_rows_by_label.setdefault(label, row)
            selected = []
            for entry in reviewed:
                identity = board.identities[entry.key]
                model_name = (
                    entry.name
                    if board.effort_in_model_name and entry.upstream_id
                    else identity.model_name
                )
                selected.append(
                    (
                        paper_ids.get(identity.paper_key),
                        model_name + board.model_name_suffix,
                        identity.is_open,
                        entry.hf_model_url or identity.hf_model_url,
                        entry,
                    )
                )
            backed_papers = (
                {
                    paper.id
                    for paper in self.db.query(Paper)
                    .filter(Paper.id.in_({m.paper_id for m in matched.values()}))
                    .all()
                    if is_paper_backed(paper)
                }
                if board.paper_backed_only
                else None
            )
            matched_parameters: dict[str, int] = {}
            for entry in new_entries:
                match = matched.get(match_key(entry))
                kept = (
                    match is None
                    and board.keep_row_paper
                    and (row := managed_rows_by_label.get(entry.label)) is not None
                )
                if kept:
                    match = MatchedModel(
                        row.paper_id,
                        row.model_name,
                        bool(row.is_open),
                        row.hf_model_url,
                    )
                    matched[match_key(entry)] = match
                if match is None:
                    stats.unreviewed.append(entry.label)
                    continue
                if (
                    not kept
                    and backed_papers is not None
                    and match.paper_id not in backed_papers
                ):
                    stats.not_paper_backed.append(entry.label)
                    continue
                model_name = (
                    entry.name if board.effort_in_model_name else match.model_name
                )
                selected.append(
                    (
                        match.paper_id,
                        model_name + board.model_name_suffix,
                        match.is_open or entry.is_open,
                        entry.hf_model_url or match.hf_model_url,
                        entry,
                    )
                )
                (stats.kept_paper if kept else stats.auto_matched).append(entry.label)
                if match.num_parameters is not None:
                    matched_parameters[entry.label] = match.num_parameters
            if board.resolve is None:
                matcher.report_unmatched(
                    [e.model for e in new_entries if e.model.name not in matched]
                )
            best: dict[tuple[int, str, str | None], tuple] = {}
            for item in selected:
                paper_id, model_name, _, _, entry = item
                if paper_id is None:
                    stats.missing_papers.append(entry.label)
                    continue
                key = (
                    (paper_id, entry.harness)
                    if board.row_per_paper
                    else (paper_id, model_name, entry.harness)
                )
                if key not in best or self._better(entry.value, best[key][4].value):
                    best[key] = item

            linked_paper_ids = {
                paper_id
                for (paper_id,) in self.db.query(PaperTask.paper_id)
                .filter(PaperTask.task_id == task.id)
                .all()
            }
            managed_count = len({id(row) for row in managed_by_label.values()})
            if len(best) < board.min_kept_fraction * managed_count:
                raise RuntimeError(
                    f"{board.source} would publish {len(best)} rows against "
                    f"{managed_count} managed rows; refusing to update the board"
                )
            managed_by_paper: dict[int, Evaluation] = {}
            for (paper_id, _), row in managed_by_label.items():
                managed_by_paper.setdefault(paper_id, row)
            legacy_by_paper: dict[int, Evaluation] = {}
            strongest_unmanaged: dict[int, Any] = {}
            for row in rows:
                methodology = row.methodology or ""
                if self._row_label(row, labels_by_key) is not None or (
                    methodology.startswith(board.managed_prefix)
                ):
                    continue
                value = (row.metrics or {}).get(board.metric)
                if board.legacy_prefixes and methodology.startswith(
                    board.legacy_prefixes
                ):
                    legacy = legacy_by_paper.get(row.paper_id)
                    if legacy is None or self._better(
                        value, legacy.metrics.get(board.metric)
                    ):
                        legacy_by_paper[row.paper_id] = row
                elif row.best_metric == board.metric and (
                    row.paper_id not in strongest_unmanaged
                    or self._better(value, strongest_unmanaged[row.paper_id])
                ):
                    strongest_unmanaged[row.paper_id] = value
            now = datetime.now(UTC)
            published: set[int] = set()
            published_labels: set[str] = set()
            for (
                paper_id,
                model_name,
                is_open,
                hf_model_url,
                entry,
            ) in best.values():
                if board.row_per_paper:
                    row, legacy = managed_by_paper.get(paper_id), None
                    if board.yield_to_unmanaged and not self._better(
                        entry.value, strongest_unmanaged.get(paper_id), ties=False
                    ):
                        if row is not None:
                            self.db.delete(row)
                            stats.deleted.append(row.model_name)
                        stats.suppressed.append(entry.label)
                        continue
                    if row is None and (legacy := legacy_by_paper.get(paper_id)):
                        if self._better(legacy.metrics.get(board.metric), entry.value):
                            stats.suppressed.append(entry.label)
                            continue
                        row = legacy
                    if row is not None and row.model_name != model_name:
                        row.model_name = model_name
                        stats.renamed += 1
                    key = (paper_id, model_name, entry.harness)
                else:
                    key = (paper_id, model_name, entry.harness)
                    row = rows_by_identity.get(key)
                if row is None and not board.row_per_paper:
                    renamed = managed_by_label.get((paper_id, entry.label))
                    if renamed is not None and id(renamed) not in published:
                        row = renamed
                        row.model_name = model_name
                        rows_by_identity[key] = row
                        stats.renamed += 1
                if row is None and not board.row_per_paper:
                    moved = managed_rows_by_label.get(entry.label)
                    if moved is not None and id(moved) not in published:
                        old_key = (moved.paper_id, moved.model_name, moved.harness)
                        if rows_by_identity.get(old_key) is moved:
                            del rows_by_identity[old_key]
                        row = moved
                        row.paper_id = paper_id
                        row.model_name = model_name
                        rows_by_identity[key] = row
                        stats.moved.append(entry.label)
                if row is None and board.adopt_unmanaged and not board.row_per_paper:
                    fallback = unmanaged_by_model.get((paper_id, model_name))
                    if fallback is not None and id(fallback) not in published:
                        row = fallback
                source_url = entry.source_url or board.url
                if row is None:
                    row = Evaluation(
                        paper_id=paper_id,
                        task_id=task.id,
                        dataset_id=dataset.id,
                        model_name=model_name,
                        harness=entry.harness,
                        is_open=is_open,
                        hf_model_url=hf_model_url,
                        source_url=source_url,
                        external=True,
                        uses_additional_data=False,
                        evaluated_on=entry.evaluated_on or now.date(),
                    )
                    self.db.add(row)
                    rows_by_identity[key] = row
                    stats.created += 1
                    notes, managed = "", False
                elif board.row_per_paper and row is legacy:
                    notes, managed = "", False
                    row.source_url = source_url
                    stats.adopted += 1
                elif not (row.methodology or "").startswith(board.managed_prefix):
                    notes, managed = (row.methodology or "").strip(), False
                    row.source_url = source_url
                    row.harness = entry.harness
                    stats.adopted += 1
                else:
                    notes, managed = self._managed_notes(row), True
                    if entry.source_url:
                        row.source_url = entry.source_url
                stored = row.metrics or {}
                listed = {board.metric: entry.value, **entry.extra_metrics}
                published_metrics = {
                    metric: _published_value(stored.get(metric), listed[metric])
                    for metric in board.metrics
                    if metric in listed
                }
                current = {
                    metric: stored[metric]
                    for metric in board.metrics
                    if metric in stored
                }
                methodology = self._methodology(entry, notes)
                if managed and (current, row.methodology) != (
                    published_metrics,
                    methodology,
                ):
                    stats.changed += 1
                row.metrics = {
                    **{
                        metric: value
                        for metric, value in stored.items()
                        if metric not in board.metrics
                    },
                    **published_metrics,
                }
                row.methodology = methodology
                row.best_metric = board.metric
                num_parameters = entry.num_parameters or matched_parameters.get(
                    entry.label
                )
                if num_parameters is not None:
                    row.num_parameters = num_parameters
                if entry.evaluated_on is not None:
                    row.evaluated_on = entry.evaluated_on
                row.updated_at = now
                if paper_id not in linked_paper_ids:
                    self.db.add(
                        PaperTask(paper_id=paper_id, task_id=task.id, source="auto")
                    )
                    linked_paper_ids.add(paper_id)
                published.add(id(row))
                published_labels.add(entry.label)
                stats.matched += 1

            reranked = set(board.metrics)
            kept_labels = (
                set(stats.missing_papers)
                if board.row_per_paper
                else upstream_labels - set(stats.not_paper_backed)
            )
            for row in rows:
                label = self._row_label(row, labels_by_key)
                stale = label in published_labels
                if (
                    id(row) in published
                    or label is None
                    or (label in kept_labels and not stale)
                    or row in self.db.deleted
                ):
                    continue
                name = (
                    f"{row.model_name} ({row.harness})"
                    if row.harness
                    else row.model_name
                )
                retire = (
                    stale
                    or board.retire_missing
                    or (board.retire_row is not None and board.retire_row(row))
                )
                if not retire or self._managed_notes(row):
                    stats.missing_upstream.append(name)
                    continue
                remaining = {
                    metric: value
                    for metric, value in row.metrics.items()
                    if metric not in board.metrics
                }
                if remaining:
                    row.metrics = remaining
                    if row.best_metric in board.metrics:
                        row.best_metric = next(iter(remaining))
                    reranked.add(row.best_metric)
                    row.updated_at = now
                else:
                    self.db.delete(row)
                stats.deleted.append(name)
            stats.missing_upstream.sort()
            stats.deleted.sort()
            self.db.flush()
            for metric in sorted(reranked):
                EvaluationService(self.db).recalculate_ranks(
                    task.id, dataset.id, metric_name=metric, commit=False
                )
            if commit:
                self.db.commit()
            else:
                self.db.rollback()
            return stats
        except Exception:
            self.db.rollback()
            raise
