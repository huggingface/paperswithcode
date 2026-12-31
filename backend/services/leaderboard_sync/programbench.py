"""Synchronize ProgramBench's living program-reconstruction leaderboard."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from math import isfinite
from typing import Any
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from backend.models.database import Evaluation
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.engine import (
    LeaderboardEntry,
    LiveLeaderboard,
    fetch_text,
)

PROGRAMBENCH_URL = "https://programbench.com/"
TASK_SLUG = "coding-agents"
DATASET_SLUG = "programbench"
PRIMARY_METRIC_NAME = "Resolved"
ALMOST_RESOLVED_METRIC_NAME = "Almost Resolved"
AVERAGE_PASS_RATE_METRIC_NAME = "Average Test Pass Rate"
HARNESS_NAME = "mini-SWE-agent"
USER_AGENT = "paperswithcode-programbench-sync/1.0"
MIN_EXPECTED_ENTRIES = 15
MAX_EXPECTED_ENTRIES = 60
_RESULTS_PATTERN = re.compile(r"\bvar\s+results\s*=\s*(\[.*?\]);", re.DOTALL)


_PAPERS: dict[str, str] = {
    "claude-fable-5-1-xhigh": "https://www.anthropic.com/claude-fable-and-mythos-5-1",
    "claude-opus-5-5-xhigh": "https://www.anthropic.com/claude-opus-5-5",
    "gpt-6-astra-max": "https://openai.com/index/gpt-6-astra/",
    "muse-wonder-full": "https://research.meta.ai/blog/muse-wonder",
    "muse-wonder-xhigh": "https://research.meta.ai/blog/muse-wonder",
    "muse-spark-1-1-xhigh": "https://ai.meta.com/blog/introducing-muse-spark-meta-model-api/",
    "muse-spark-1-2-xhigh": "https://developer.meta.com/ai/resources/blog/build-with-muse-code/",
    "muse-spark-1-3-xhigh": "https://research.meta.ai/blog/introducing-muse-spark-1-3",
    "muse-spark-1-3-max": "https://research.meta.ai/blog/introducing-muse-spark-1-3",
    "claude-opus-5-xhigh": "https://www.anthropic.com/news/claude-opus-5",
    "gpt-5-6-sol-xhigh": "https://openai.com/index/gpt-5-6/",
    "gpt-5-5-xhigh": "https://openai.com/index/introducing-gpt-5-5/",
    "gpt-5-5-high": "https://openai.com/index/introducing-gpt-5-5/",
    "gemini-3-6-flash": (
        "https://blog.google/innovation-and-ai/models-and-research/"
        "gemini-models/gemini-3-6-flash-3-5-flash-lite-3-5-flash-cyber/"
    ),
    "gpt-5-6-sol": "https://openai.com/index/gpt-5-6/",
    "claude-opus-4-8-xhigh": "https://www.anthropic.com/news/claude-opus-4-8",
    "glm-5-2": "https://z.ai/blog/glm-5.2",
    "gemini-3-7-flash": (
        "https://blog.google/innovation-and-ai/models-and-research/"
        "gemini-models/introducing-gemini-3-7-flash/"
    ),
    "claude-opus-4-7-xhigh": "https://www.anthropic.com/news/claude-opus-4-7",
    "gemini-3-5-flash": (
        "https://blog.google/innovation-and-ai/models-and-research/"
        "gemini-models/gemini-3-5/"
    ),
    "claude-opus-4-7": "https://www.anthropic.com/news/claude-opus-4-7",
    "claude-opus-4-6": "https://www.anthropic.com/news/claude-opus-4-6",
    "gpt-5-5": "https://openai.com/index/introducing-gpt-5-5/",
    "claude-sonnet-4-6": "https://www.anthropic.com/news/claude-sonnet-4-6",
    "gpt-5-4": "https://openai.com/index/introducing-gpt-5-4/",
    "gemini-3-1-pro": (
        "https://blog.google/innovation-and-ai/models-and-research/"
        "gemini-models/gemini-3-1-pro/"
    ),
    "gemini-3-flash": "https://blog.google/products-and-platforms/products/gemini/gemini-3",
    "claude-haiku-4-5": "https://www.anthropic.com/claude/haiku",
    "gpt-5-4-mini": "https://openai.com/index/introducing-gpt-5-4-mini-and-nano/",
    "gpt-5-mini": "https://openai.com/index/introducing-gpt-5/",
}


_OPEN_MODELS = {"glm-5-2"}

MODEL_PAPER_IDENTITIES: dict[str, ModelIdentity] = {
    slug: ModelIdentity(slug, source_url=url, is_open=slug in _OPEN_MODELS)
    for slug, url in _PAPERS.items()
}
_EFFORT_SUFFIX = re.compile(r"\s*\([^()]*\)$")
_LEGACY_UPSTREAM_ID = re.compile(r" upstream_id=([^;]+);")


@dataclass(frozen=True)
class ProgramBenchEntry:
    upstream_id: str
    model: str
    provider: str
    harness: str
    average_test_pass_rate: float
    resolved: float
    almost_resolved: float
    evaluated_on: date
    source_url: str


def _percentage(text: str, *, field_name: str, upstream_id: str) -> float:
    raw = text.replace("%", "").strip()
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(
            f"ProgramBench {field_name} is invalid for {upstream_id}"
        ) from exc
    if not isfinite(value) or not 0 <= value <= 100:
        raise ValueError(
            f"ProgramBench {field_name} is outside 0-100 for {upstream_id}"
        )
    return value


def _fraction_percentage(value: Any, *, field_name: str, upstream_id: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"ProgramBench {field_name} is invalid for {upstream_id}")
    percentage = float(value) * 100
    if not isfinite(percentage) or not 0 <= percentage <= 100:
        raise ValueError(f"ProgramBench {field_name} is outside 0-1 for {upstream_id}")
    return percentage


def parse_programbench_leaderboard(html: str) -> list[ProgramBenchEntry]:
    """Validate the server-rendered leaderboard before it can affect rows."""
    if not isinstance(html, str) or not html.strip():
        raise TypeError("ProgramBench response must be non-empty HTML")
    match = _RESULTS_PATTERN.search(html)
    if match is None:
        raise ValueError("ProgramBench response has no embedded results payload")
    try:
        raw_results = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise ValueError("ProgramBench embedded results are invalid JSON") from exc
    if not isinstance(raw_results, list):
        raise TypeError("ProgramBench embedded results must be a list")

    results: dict[str, dict[str, Any]] = {}
    for raw in raw_results:
        if not isinstance(raw, dict):
            raise TypeError("ProgramBench result rows must be objects")
        upstream_id = raw.get("slug")
        if (
            not isinstance(upstream_id, str)
            or not upstream_id
            or len(upstream_id) > 255
        ):
            raise ValueError("ProgramBench result has an invalid slug")
        if upstream_id in results:
            raise ValueError("ProgramBench response contains duplicate run slugs")
        results[upstream_id] = raw

    soup = BeautifulSoup(html, "html.parser")
    table = soup.select_one("table.lb-table")
    if table is None:
        raise ValueError("ProgramBench response has no leaderboard table")
    entries: list[ProgramBenchEntry] = []
    table_ids: set[str] = set()
    for row in table.select("tbody tr[data-href]"):
        href = row.get("data-href")
        if not isinstance(href, str):
            raise TypeError("ProgramBench row has no run URL")
        href_parts = href.strip("/").split("/")
        if len(href_parts) != 2 or href_parts[0] != "run" or not href_parts[1]:
            raise ValueError(f"ProgramBench row has an invalid run URL: {href}")
        upstream_id = href_parts[1]
        if upstream_id in table_ids:
            raise ValueError("ProgramBench table contains duplicate run slugs")
        raw = results.get(upstream_id)
        if raw is None:
            raise ValueError(f"ProgramBench result payload is missing {upstream_id}")
        model_node = row.select_one(".model-name")
        harness_node = row.select_one(".col-agent")
        resolved_node = row.select_one(
            ".col-num.resolved-highlight, .col-num.resolved-zero"
        )
        if None in (model_node, harness_node, resolved_node):
            raise ValueError(f"ProgramBench table row is malformed for {upstream_id}")
        model = model_node.get_text(" ", strip=True)
        harness = harness_node.get_text(" ", strip=True)
        provider = row.get("data-provider")
        if not isinstance(provider, str) or not provider.strip():
            raise ValueError(f"ProgramBench provider is invalid for {upstream_id}")
        if raw.get("model") != model or raw.get("provider") != provider:
            raise ValueError(
                f"ProgramBench table and result payload disagree for {upstream_id}"
            )
        if harness != HARNESS_NAME:
            raise ValueError(
                f"ProgramBench harness changed for {upstream_id}: {harness!r}"
            )
        average_test_pass_rate = _fraction_percentage(
            raw.get("score"), field_name="score", upstream_id=upstream_id
        )
        almost_resolved = _fraction_percentage(
            raw.get("near"), field_name="near", upstream_id=upstream_id
        )
        timestamp = raw.get("date")
        if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
            raise TypeError(f"ProgramBench date is invalid for {upstream_id}")
        evaluated_on = datetime.fromtimestamp(float(timestamp) / 1000, UTC).date()
        table_ids.add(upstream_id)
        entries.append(
            ProgramBenchEntry(
                upstream_id=upstream_id,
                model=model,
                provider=provider,
                harness=harness,
                average_test_pass_rate=round(average_test_pass_rate, 4),
                resolved=_percentage(
                    resolved_node.get_text(" ", strip=True),
                    field_name="resolved rate",
                    upstream_id=upstream_id,
                ),
                almost_resolved=round(almost_resolved, 4),
                evaluated_on=evaluated_on,
                source_url=urljoin(PROGRAMBENCH_URL, href),
            )
        )

    if not MIN_EXPECTED_ENTRIES <= len(entries) <= MAX_EXPECTED_ENTRIES:
        raise ValueError(
            f"ProgramBench returned {len(entries)} rows; expected "
            f"{MIN_EXPECTED_ENTRIES}-{MAX_EXPECTED_ENTRIES}"
        )
    if table_ids != set(results):
        raise ValueError("ProgramBench table and result payload run sets disagree")
    return entries


def fetch_programbench_leaderboard(
    client: httpx.Client | None = None,
) -> list[ProgramBenchEntry]:
    return parse_programbench_leaderboard(
        fetch_text(PROGRAMBENCH_URL, client, user_agent=USER_AGENT)
    )


def leaderboard_entries(entries: list[ProgramBenchEntry]) -> list[LeaderboardEntry]:
    return [
        LeaderboardEntry(
            name=entry.model,
            value=entry.resolved,
            detail=(
                f"{entry.resolved:g}% resolved, {entry.almost_resolved:g}% almost "
                f"resolved, {entry.average_test_pass_rate:g}% average hidden "
                "behavioral-test pass rate"
            ),
            harness=entry.harness,
            lab=entry.provider,
            source_url=entry.source_url,
            evaluated_on=entry.evaluated_on,
            upstream_id=entry.upstream_id,
            match_name=_EFFORT_SUFFIX.sub("", entry.model),
            extra_metrics={
                ALMOST_RESOLVED_METRIC_NAME: entry.almost_resolved,
                AVERAGE_PASS_RATE_METRIC_NAME: entry.average_test_pass_rate,
            },
        )
        for entry in entries
    ]


def fetch_programbench(client: httpx.Client | None = None) -> list[LeaderboardEntry]:
    return leaderboard_entries(fetch_programbench_leaderboard(client))


def legacy_upstream_id(row: Evaluation) -> str | None:
    match = _LEGACY_UPSTREAM_ID.search(row.methodology or "")
    return match[1] if match else None


BOARD = LiveLeaderboard(
    source="ProgramBench",
    provider="programbench",
    url=PROGRAMBENCH_URL,
    task_slug=TASK_SLUG,
    dataset_slug=DATASET_SLUG,
    metric=PRIMARY_METRIC_NAME,
    extra_metrics=(ALMOST_RESOLVED_METRIC_NAME, AVERAGE_PASS_RATE_METRIC_NAME),
    identities=MODEL_PAPER_IDENTITIES,
    min_selected=MIN_EXPECTED_ENTRIES,
    adopt_unmanaged=False,
    effort_in_model_name=True,
    legacy_key=legacy_upstream_id,
    protocol=(
        "All published program-reconstruction tasks with the mini-SWE-agent "
        "harness; resolved means every hidden behavioral test passes and almost "
        "resolved means at least 95% pass."
    ),
)
